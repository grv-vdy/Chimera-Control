#include "stdafx.h"
#include "Hamamatsu/HamamatsuCameraThreadImageGrabber.h"
#include "HamamatsuCameraCore.h"
#include "DataLogging/DataLogger.h"
#include <QThread>
#include <chrono>

HamamatsuCameraThreadImageGrabber::HamamatsuCameraThreadImageGrabber(cameraThreadImageGrabberInput* input_)
	:input(input_) {}

HamamatsuCameraThreadImageGrabber::~HamamatsuCameraThreadImageGrabber()
{
	// This worker owns the input struct it was handed by the window.
	delete input;
}

void HamamatsuCameraThreadImageGrabber::prepareCruncherExit()
{
	if (input == nullptr) { return; }
	if (input->Hamamatsu != nullptr) {
		input->Hamamatsu->threadExpectingAcquisition = false;
	}
	if (input->cruncherThreadActive != nullptr) {
		*input->cruncherThreadActive = false;
	}
	// Wake the atom-cruncher with a sentinel image so it notices the exit flag and returns.
	NormalImage exitImage;
	exitImage.picStat = { 18446744073709551615ULL, 0, 0 };
	exitImage.image = Matrix<uint16_t>();
	if (input->Hamamatsu != nullptr) {
		input->Hamamatsu->getGrabberQueue()->push(exitImage);
	}
}

// Single per-run acquisition loop. For each expected picture: wait for a frame (external trigger in
// real mode, simulated in safe mode), copy it out of the camera buffer, then hand it to the window
// display/save slot (via pictureGrabbed) and the atom-cruncher queue. Runs on its own QThread and
// returns when the run finishes or is aborted.
void HamamatsuCameraThreadImageGrabber::process()
{
	HamamatsuCameraCore* cam = (input != nullptr) ? input->Hamamatsu : nullptr;
	if (cam == nullptr) {
		QThread::currentThread()->quit();
		return;
	}

	// Settings are fixed for the whole run: take ONE copy here instead of re-copying the full settings
	// struct (with its vectors) on every frame.
	HamamatsuRunSettings runSettings = cam->getHamamatsuRunSettings();
	const unsigned long long totalPics = runSettings.totalPicsInExperiment();
	const unsigned rows = static_cast<unsigned>(runSettings.imageSettings.height());
	const unsigned cols = static_cast<unsigned>(runSettings.imageSettings.width());
	unsigned long long pictureNumber = 0;

	while (pictureNumber < totalPics && cam->isRunning())
	{
		// Exposure is programmed once when the camera is armed (programSettings) and applies to every
		// frame; it is deliberately NOT reprogrammed per frame (that slowed acquisition and can trigger
		// DCAM's exposure-change lockout, dropping edges).
		if (!cam->safemode)
		{
			// Wait for the next frame. dcamwait times out roughly every second; keep re-waiting while
			// the run is active (external triggers can arrive slowly). Bail on stop or a genuine error.
			bool gotFrame = false;
			while (cam->isRunning())
			{
				try {
					cam->waitForAcquisition(pictureNumber, 1000);
					gotFrame = true;
					break;
				}
				catch (ChimeraError& e) {
					if (e.whatBare() == "AT_ERR_TIMEDOUT") {
						continue; // no trigger yet; keep waiting while the camera is running
					}
					if (e.whatBare() == "AT_ERR_ABORTED") {
						break; // wait released by an abort/stop; exit quietly
					}
					emit error(e.qtrace(), 0);
					emit pauseExperiment();
					break;
				}
			}
			if (!gotFrame) { break; }
		}
		else
		{
			// Safe mode: no camera, so no frames - exit straight away (nothing displayed or saved).
			break;
		}

		// acquireImageData() uses (currentPictureNumber - 1) for its internal per-repetition indexing,
		// so hand it a 1-based number.
		cam->updatePictureNumber(pictureNumber + 1);
		try
		{
			if (rows == 0 || cols == 0) {
				// Nothing usable (zero-size image parameters); skip it.
				pictureNumber++;
				continue;
			}
			std::pair<int, int> repVar = cam->getCurrentRepVarNumber(pictureNumber);

			NormalImage grabbed;
			grabbed.picStat = { pictureNumber, static_cast<unsigned>(repVar.first),
								static_cast<unsigned>(repVar.second) };
			// Copy the frame once, directly from the DCAM buffer into this 16-bit image.
			grabbed.image = Matrix<uint16_t>(rows, cols);
			cam->acquireImageData(grabbed.image.data.data(), grabbed.image.size());

			// Hand off first so neither the atom-cruncher nor the display waits on the disk.
			cam->getGrabberQueue()->push(grabbed);
			emit pictureGrabbed(grabbed);

			if (input->imageTimes != nullptr) {
				input->imageTimes->push_back(std::chrono::high_resolution_clock::now());
			}

			// Then save the frame here, on this thread (not on the GUI thread after drawing, which let the
			// end-of-run file close overtake the last frame).
			if (input->logger != nullptr) {
				if (!input->logger->isFileOpen()) {
					thrower("ERROR: Hamamatsu frame " + str(pictureNumber) + " arrived after the data file was "
						"closed; it was not saved.");
				}
				input->logger->writeHamamatsuPic(grabbed.image, runSettings.imageSettings);
			}
		}
		catch (ChimeraError& err)
		{
			emit error(err.qtrace(), 0);
			emit pauseExperiment();
			break;
		}
		pictureNumber++;
	}

	// Tell the experiment thread how many frames were handled (saved, if a data file was attached) so it can
	// report "finished" — and the file can be closed — only after the last one. Covers every exit path.
	cam->markFramesDone(pictureNumber);
	prepareCruncherExit();
	QThread::currentThread()->quit();
}
