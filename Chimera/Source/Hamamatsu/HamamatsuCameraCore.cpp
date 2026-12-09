#include "stdafx.h"
#include "dcamapi4.h"
#include "dcamprop.h"
#include "HamamatsuCameraCore.h"
#include "HamamatsuRunMode.h"
#include "HamamatsuTriggerModes.h"
#include "PrimaryWindows/QtHamamatsuWindow.h"
#include <chrono>
#include <process.h>
#include <algorithm>
#include <numeric>
#include <cmath>

std::string HamamatsuCameraCore::getSystemInfo()
{
	return flume.getSystemInfo();
}

std::string HamamatsuCameraCore::getTimingSummary()
{
	return flume.getTimingSummary();
}

HamamatsuCameraCore::HamamatsuCameraCore(bool safemode_option) : flume(), safemode(safemode_option)
{
	cameraIsRunning = false;
	cameraThreadExitIndicator = false;
	plottingMutex = CreateMutex(NULL, FALSE, NULL);
	imagesMutex = CreateMutex(NULL, FALSE, NULL);
}

HamamatsuCameraCore::HamamatsuCameraCore() : HamamatsuCameraCore(HAM_SAFEMODE)
{
}

HamamatsuCameraCore::~HamamatsuCameraCore()
{
	if (plottingMutex != NULL)
	{
		CloseHandle(plottingMutex);
	}
	if (imagesMutex != NULL)
	{
		CloseHandle(imagesMutex);
	}
}

void HamamatsuCameraCore::initializeClass(chronoTimes* imageTimes)
{
	threadInput.imageTimes = imageTimes;
	threadInput.camera = this;
	threadInput.spuriousWakeupHandler = false;
	// begin the camera wait thread.
	_beginthreadex(NULL, 0, &HamamatsuCameraCore::cameraThread, &threadInput, 0, &cameraThreadID);
}

void HamamatsuCameraCore::updatePictureNumber(ULONGLONG newNumber)
{
	currentPictureNumber = newNumber;
}

void HamamatsuCameraCore::pauseThread()
{
	// Camera should not be taking images anymore at this point.
	threadInput.spuriousWakeupHandler = false;
}

void HamamatsuCameraCore::onFinish()
{
	threadInput.signaler.notify_all();
	cameraIsRunning = false;
	// Fully un-arm: stop the DCAM acquisition (dcamcap_stop) so the camera returns to idle and can be
	// cleanly re-armed for the next run. Guarded for safemode and wrapped so it never throws out of here
	// (this is called from GUI slots, the finish path, and abort).
	if (!HAM_SAFEMODE)
	{
		// Release the grabber if it is blocked in dcamwait_start, so it exits immediately instead of
		// on the next 1 s wait timeout. cameraIsRunning is already false, so it won't re-wait.
		flume.abortWait();
		try { flume.abortAcquisition(); }
		catch (ChimeraError&) {}
	}
}

/*
 * this thread watches the camera for pictures and when it sees a picture lets the main thread know via a message.
 * it gets initialized at the start of the program and is basically always running.
 */
unsigned __stdcall HamamatsuCameraCore::cameraThread(void* voidPtr)
{
	cameraThreadInput* input = (cameraThreadInput*)voidPtr;
	std::unique_lock<std::mutex> lock(input->runMutex);
	int safeModeCount = 0;
	long pictureNumber = 0;
	bool armed = false;

	while (!input->camera->cameraThreadExitIndicator)
	{
		input->signaler.wait(lock, [input, &safeModeCount]() { return input->spuriousWakeupHandler; });
		if (!HAM_SAFEMODE)
		{
			try
			{
				std::cout << "Hello";

				if (armed && (input->camera->flagChecker) && input->camera->currentThreadPictureNumber == 0)
				{
					if (pictureNumber == 0)
					{
						// Acquisition finished
					}
				}
				else
				{
					if (pictureNumber % 2 == 0)
					{
						(*input->imageTimes).push_back(std::chrono::high_resolution_clock::now());
					}
					armed = true;

					if (true)
					{
						try
						{
							input->camera->flume.getAcquisitionProgress(pictureNumber);
							input->camera->initialChecker = true;
						}
						catch (ChimeraError& exception)
						{
							emit input->camera->cameraErrorOccurred(QString::fromStdString(exception.what()));
						}

						if (pictureNumber != 0)
						{
							if (input->camera->currentThreadPictureNumber == 0 && input->camera->initialChecker == true)
							{
								input->camera->currentThreadPictureNumber = 1;
								input->camera->frameIndexQueue.push(input->camera->currentThreadPictureNumber);
							}
							else if (input->camera->currentThreadPictureNumber < pictureNumber)
							{
								input->camera->currentThreadPictureNumber += 1;
								input->camera->frameIndexQueue.push(input->camera->currentThreadPictureNumber);
							}
							if (input->camera->currentThreadPictureNumber == input->camera->runSettings.totalPicsInExperiment())
							{
								pictureNumber = 0;
								input->camera->flagChecker = true;
								input->camera->initialChecker = false;
								input->camera->frameIndexQueue.push(-1);
								input->camera->currentThreadPictureNumber = 0;
							}
						}
					}
				}
			}
			catch (ChimeraError&)
			{
				// Error handling
			}
		}
		else
		{
			// simulate an actual wait.
			Sleep(100);
			if (pictureNumber % 2 == 0)
			{
				(*input->imageTimes).push_back(std::chrono::high_resolution_clock::now());
			}
			if (input->camera->cameraIsRunning && safeModeCount < input->camera->runSettings.totalPicsInExperiment())
			{
				if (input->camera->runSettings.cameraMode == "Kinetic Series Mode"
					|| input->camera->runSettings.cameraMode == "Accumulation Mode")
				{
					safeModeCount++;
					emit input->camera->cameraProgressUpdated(safeModeCount);
				}
				else
				{
					emit input->camera->cameraProgressUpdated(1);
				}
			}
			else
			{
				input->camera->cameraIsRunning = false;
				safeModeCount = 0;
				emit input->camera->cameraFinished();
				input->spuriousWakeupHandler = false;
			}
		}
	}
	return 0;
}

/*
 * Get whatever settings the camera is currently using in it's operation, assuming it's operating.
 */
HamamatsuRunSettings HamamatsuCameraCore::getSettings() const
{
	return runSettings;
}

HamamatsuRunSettings HamamatsuCameraCore::getSettingsFromConfig(ConfigStream& configFile) const
{
	HamamatsuRunSettings newSettings = runSettings;
	configFile >> newSettings.controlCamera;
	configFile >> newSettings.triggerMode;
	// Canonicalize the trigger token (maps legacy "External" -> "Edge"; defaults to Edge if unknown).
	try {
		newSettings.triggerMode = HamamatsuTriggerMode::toStr(HamamatsuTriggerMode::fromStr(newSettings.triggerMode));
	}
	catch (ChimeraError&) {
		newSettings.triggerMode = HamamatsuTriggerMode::toStr(HamamatsuTriggerMode::mode::Edge);
	}
	std::string acquisitionModeTxt;
	configFile >> acquisitionModeTxt;
	newSettings.acquisitionMode = static_cast<int>(HamamatsuRunModes::fromStr(acquisitionModeTxt));
	configFile >> newSettings.frameRate;
	configFile >> newSettings.temperatureSetting;

	unsigned exposureNum = 0;
	configFile >> exposureNum;
	newSettings.exposureTimes.clear();
	newSettings.exposureTimes.reserve(exposureNum);
	for (unsigned idx = 0; idx < exposureNum; ++idx) {
		double exposure = 0;
		configFile >> exposure;
		newSettings.exposureTimes.push_back(exposure);
	}

	// Continuous mode was removed; consume its (now-placeholder) token to keep the positional format.
	bool retiredContinuousMode = false;
	configFile >> retiredContinuousMode;
	configFile >> newSettings.picsPerRepetition;
	return newSettings;
}

void HamamatsuCameraCore::setSettings(HamamatsuRunSettings settingsToSet)
{
	runSettings = settingsToSet;
}

void HamamatsuCameraCore::programSettings()
{
	// Program the current run settings to the camera without starting an acquisition. Used by the
	// "Program Now" button (settings/temperature only); armCamera() also calls this before capturing.
	setImageParametersToCamera();

	// Program exposure(s) unless we're in Level trigger mode, where the exposure length is defined by
	// the external TTL high-time and the camera ignores the exposure-time property.
	if (runSettings.triggerMode != HamamatsuTriggerMode::toStr(HamamatsuTriggerMode::mode::Level))
	{
		setExposures();
	}
	setTemperature();
	setCoolerMode();
	setFanMode();

	setCameraTriggerMode();
	setCameraMode();
}

void HamamatsuCameraCore::resetFramesDone(bool armed)
{
	std::lock_guard<std::mutex> lock(framesDoneMutex);
	framesArmed = armed;
	framesDone = false;
	framesSavedCount = 0;
	framesExpectedCount = armed ? runSettings.totalPicsInExperiment() : 0;
}

void HamamatsuCameraCore::markFramesDone(unsigned long long framesSaved)
{
	{
		std::lock_guard<std::mutex> lock(framesDoneMutex);
		framesSavedCount = framesSaved;
		framesDone = true;
	}
	framesDoneCv.notify_all();
}

bool HamamatsuCameraCore::waitForAllFrames(unsigned timeoutMs, unsigned long long& framesSaved,
	unsigned long long& framesExpected)
{
	std::unique_lock<std::mutex> lock(framesDoneMutex);
	framesExpected = framesExpectedCount;
	framesSaved = framesSavedCount;
	if (!framesArmed)
	{
		return true; // camera wasn't armed this run; nothing to wait for
	}
	framesDoneCv.wait_for(lock, std::chrono::milliseconds(timeoutMs), [this]() { return framesDone; });
	framesSaved = framesSavedCount;
	const bool ok = framesDone && framesSavedCount >= framesExpectedCount;
	framesArmed = false; // only wait once per run
	return ok;
}

void HamamatsuCameraCore::armCamera(QtHamamatsuWindow* camWin, double& minKineticCycleTime)
{
	/// Set a bunch of parameters.
	// Set to 1 MHz readout rate in both cases

	// deallocate any existing buffer because this can create problems
	DCAMERR err = DCAMERR_NONE;
	if (!HAM_SAFEMODE)
	{
		err = dcambuf_release(flume.hdcam);
	}

	flagChecker = false;
	currentFrameAccessedIndex = 0;

	int32 status;
	flume.queryStatus(status);

	// Push all the user settings to the camera (ROI, exposure, temperature, trigger, readout).
	programSettings();

	// Allocate a recycling frame buffer. Rather than reserving one slot per picture for the whole run
	// (which scales unbounded with run length and is enormous over a frame grabber), size a ring just
	// big enough to absorb a brief reader stall; acquireImageData() copies each frame out promptly and
	// detects a lap if the reader ever falls too far behind.
	bufferFrameCount = computeCaptureBufferSize();
	if (!HAM_SAFEMODE)
	{
		err = dcambuf_alloc(flume.hdcam, bufferFrameCount);
		if (failed(err))
		{
			thrower("ERROR: dcambuf_alloc failed to allocate " + str(bufferFrameCount)
				+ " frames. DCAMERR code: " + str(static_cast<int>(err)));
		}
	}
	// The image-grabber thread (started by the window right after arming) is now the sole acquisition
	// loop, so the legacy internal cameraThread is intentionally left idle (not woken here).
	currentFrameIndex = 0;
	try {
		flume.startAcquisition();
	}
	catch (ChimeraError&) {
		// Capture didn't start: free the buffer so the camera is left idle, not half-armed.
		if (!HAM_SAFEMODE) {
			dcambuf_release(flume.hdcam);
		}
		throw;
	}

	// Only now is the camera really armed. Expect totalPicsInExperiment frames from the grabber (started
	// right after this returns). Safe mode produces no frames, so nothing to wait for.
	cameraIsRunning = true;
	resetFramesDone(!HAM_SAFEMODE);
}

int32 HamamatsuCameraCore::computeCaptureBufferSize()
{
	// The ring only needs to hold frames not yet copied out. Size it from a stall headroom, then clamp
	// so it never splits a repetition and never exceeds the whole (finite) run.
	const unsigned long long totalPics = runSettings.totalPicsInExperiment();
	const long long picsPerRep = runSettings.picsPerRepetition > 0
		? static_cast<long long>(runSettings.picsPerRepetition) : 1;

	// External triggers only: the incoming trigger rate is unknown, so use a repetition-based margin.
	long long ring = picsPerRep * CAPTURE_BUFFER_HEADROOM_REPS;
	if (ring < picsPerRep) { ring = picsPerRep; }                 // never split a repetition across a lap
	if (ring < CAPTURE_BUFFER_MIN_FRAMES) { ring = CAPTURE_BUFFER_MIN_FRAMES; }
	if (totalPics > 0 && ring > static_cast<long long>(totalPics)) { ring = static_cast<long long>(totalPics); }

	return static_cast<int32>(ring);
}

void HamamatsuCameraCore::acquireImageData(uint16_t* dest, size_t destPixels)
{
	const size_t imageWidth = static_cast<size_t>(runSettings.imageSettings.width());
	const size_t imageHeight = static_cast<size_t>(runSettings.imageSettings.height());
	if (dest == nullptr || imageWidth == 0 || imageHeight == 0 || destPixels != imageWidth * imageHeight)
	{
		thrower("ERROR: Hamamatsu acquireImageData destination (" + str(destPixels) + " px) doesn't match the ROI ("
			+ str(imageWidth) + " x " + str(imageHeight) + ").");
	}
	if (!HAM_SAFEMODE)
	{
		// Lap detection: the recycling ring only holds the most recent bufferFrameCount frames. If the
		// reader has fallen so far behind that the frame we want was already overwritten, raise a clear
		// error instead of handing back a stale/torn frame.
		DCAMCAP_TRANSFERINFO xferInfo;
		memset(&xferInfo, 0, sizeof(xferInfo));
		xferInfo.size = sizeof(xferInfo);
		DCAMERR xerr = dcamcap_transferinfo(flume.hdcam, &xferInfo);
		if (!failed(xerr) && bufferFrameCount > 0)
		{
			const long long oldestStillBuffered =
				static_cast<long long>(xferInfo.nFrameCount) - static_cast<long long>(bufferFrameCount);
			if (static_cast<long long>(currentFrameIndex) < oldestStillBuffered)
			{
				thrower("ERROR: Hamamatsu frame " + str(currentFrameIndex) + " was overwritten before it "
					"could be read (reader fell behind the " + str(bufferFrameCount) + "-frame buffer). "
					"Frames were dropped - lower the frame rate or increase the buffer headroom.");
			}
		}

		DCAMBUF_FRAME bufframe;
		memset(&bufframe, 0, sizeof(bufframe));
		bufframe.size = sizeof(bufframe);
		// dcambuf_lockframe takes the slot inside the ring (0 .. bufferFrameCount-1), not the absolute
		// frame count: frame N lives in slot N % bufferFrameCount. (The lap check above uses the absolute count.)
		bufframe.iFrame = static_cast<int32>(currentFrameIndex % bufferFrameCount);
		currentFrameIndex += 1;

		DCAMERR err = dcambuf_lockframe(flume.hdcam, &bufframe);
		if (failed(err))
		{
			thrower("ERROR: dcambuf_lockframe failed. DCAMERR code: " + str(static_cast<int>(err)));
		}

		// The sensor delivers 16-bit pixels; keep them 16-bit on the host and copy whole rows (memcpy).
		// rowbytes can exceed width*2 (row padding), so step the source by rowbytes, not by width.
		const size_t width = static_cast<size_t>(bufframe.width);
		const size_t height = static_cast<size_t>(bufframe.height);
		if (width != imageWidth || height != imageHeight)
		{
			thrower("ERROR: Hamamatsu frame is " + str(width) + " x " + str(height) + " but the ROI is "
				+ str(imageWidth) + " x " + str(imageHeight) + ".");
		}
		if (bufframe.type != 0 && bufframe.type != DCAM_PIXELTYPE_MONO16)
		{
			thrower("ERROR: Hamamatsu frame pixel type " + str(static_cast<int>(bufframe.type))
				+ " is not 16-bit mono.");
		}
		const size_t rowBytes = width * sizeof(uint16_t);
		const uint8_t* src = static_cast<const uint8_t*>(bufframe.buf);
		const size_t srcStride = bufframe.rowbytes > 0 ? static_cast<size_t>(bufframe.rowbytes) : rowBytes;
		if (srcStride == rowBytes)
		{
			memcpy(dest, src, rowBytes * height);
		}
		else
		{
			// Row padding isn't expected on this camera; fail loudly rather than return a bad frame.
			thrower("ERROR: Hamamatsu frame has row padding (rowbytes " + str(srcStride)
				+ " vs " + str(rowBytes) + "); not supported.");
		}
	}
	else
	{
		return;
	}
}

void HamamatsuCameraCore::setCameraTriggerMode()
{
	if (HAM_SAFEMODE)
	{
		// No hardware to program in safemode.
		return;
	}
	if (flume.hdcam == NULL)
	{
		thrower("ERROR: cannot set trigger mode; Hamamatsu camera handle is null.");
	}

	// Set a DCAM property and convert any failure into a ChimeraError (callers catch ChimeraError).
	auto setProp = [&](int32 idprop, double value, const std::string& what)
	{
		DCAMERR err = dcamprop_setvalue(flume.hdcam, idprop, value);
		if (failed(err))
		{
			thrower("ERROR: failed to set Hamamatsu trigger property (" + what
				+ "). DCAMERR code: " + str(static_cast<int>(err)));
		}
	};

	const std::string mode = runSettings.triggerMode;
	if (mode == HamamatsuTriggerMode::toStr(HamamatsuTriggerMode::mode::Level))
	{
		// External level ("bulb"): shutter stays open while the TTL is high, so the exposure
		// length equals the TTL high-time and the exposure-time setting is ignored.
		setProp(DCAM_IDPROP_TRIGGERSOURCE, DCAMPROP_TRIGGERSOURCE__EXTERNAL, "source=external");
		setProp(DCAM_IDPROP_TRIGGERPOLARITY, DCAMPROP_TRIGGERPOLARITY__POSITIVE, "polarity=positive");
		setProp(DCAM_IDPROP_TRIGGER_MODE, DCAMPROP_TRIGGER_MODE__NORMAL, "trigger_mode=normal");
		setProp(DCAM_IDPROP_TRIGGERACTIVE, DCAMPROP_TRIGGERACTIVE__LEVEL, "active=level");
		// True global exposure: exposure starts after all rows are reset, so every row exposes in the same window.
		setProp(DCAM_IDPROP_TRIGGER_GLOBALEXPOSURE, DCAMPROP_TRIGGER_GLOBALEXPOSURE__DELAYED, "globalexposure=delayed");
		// In Level mode the exposure is the TTL high-time, so hand exposure control to the trigger rather
		// than a fixed exposure-time value. Best-effort: not verified on this model and not essential, so
		// ignore any failure instead of throwing (it must not break Level arming).
		dcamprop_setvalue(flume.hdcam, DCAM_IDPROP_EXPOSURETIME_CONTROL, DCAMPROP_EXPOSURETIME_CONTROL__OFF);
	}
	else
	{
		// Edge (default): each rising external edge captures one frame using the configured
		// exposure time.
		setProp(DCAM_IDPROP_TRIGGERSOURCE, DCAMPROP_TRIGGERSOURCE__EXTERNAL, "source=external");
		setProp(DCAM_IDPROP_TRIGGERPOLARITY, DCAMPROP_TRIGGERPOLARITY__POSITIVE, "polarity=positive");
		setProp(DCAM_IDPROP_TRIGGER_MODE, DCAMPROP_TRIGGER_MODE__NORMAL, "trigger_mode=normal");
		setProp(DCAM_IDPROP_TRIGGERACTIVE, DCAMPROP_TRIGGERACTIVE__EDGE, "active=edge");
		// True global exposure: exposure starts after all rows are reset, so every row exposes in the same window.
		setProp(DCAM_IDPROP_TRIGGER_GLOBALEXPOSURE, DCAMPROP_TRIGGER_GLOBALEXPOSURE__DELAYED, "globalexposure=delayed");
	}
}

void HamamatsuCameraCore::queueBuffers(ULONGLONG pictureNumber)
{
	UNREFERENCED_PARAMETER(pictureNumber);
}

void HamamatsuCameraCore::waitForAcquisition(ULONGLONG pictureNumber, unsigned timeoutMs)
{
	UNREFERENCED_PARAMETER(pictureNumber);
	UNREFERENCED_PARAMETER(timeoutMs);
	DCAMERR err = DCAMERR_NONE;
	flume.waitForAcquisition(err);
	if (err == DCAMERR_TIMEOUT) {
		thrower("AT_ERR_TIMEDOUT");
	}
	if (err == DCAMERR_ABORT) {
		// Wait released by dcamwait_abort (run stopped / aborted) - not a real error.
		thrower("AT_ERR_ABORTED");
	}
	if (failed(err)) {
		thrower("ERROR: dcamwait_start failed. DCAMERR code: " + str(static_cast<int>(err)));
	}
}

int HamamatsuCameraCore::queryStatus()
{
	return flume.queryStatus();
}

void HamamatsuCameraCore::preparationChecks() const
{
	if (runSettings.picsPerRepetition == 0) {
		thrower("ERROR: pictures-per-repetition is zero.");
	}
	if (runSettings.exposureTimes.empty()) {
		thrower("ERROR: no exposure times configured.");
	}
}


void HamamatsuCameraCore::setTemperature()
{
	// Get the current temperature
	if (runSettings.temperatureSetting < -35 || runSettings.temperatureSetting > 25)
	{
		thrower("Warning: The selected temperature is outside the normal camera range (-35 through 25 C).");
	}
	// Procedure to initiate cooling
	changeTemperatureSetting(false);
}

void HamamatsuCameraCore::changeTemperatureSetting(bool turnTemperatureControlOff)
{
	char aBuffer[256];
	int minimumAllowedTemp, maximumAllowedTemp;
	// the default, in case the program is in safemode.
	minimumAllowedTemp = -35;
	maximumAllowedTemp = 25;
	// clear buffer
	wsprintf(aBuffer, "");
	// check if temp is in valid range
	if (runSettings.temperatureSetting < minimumAllowedTemp || runSettings.temperatureSetting > maximumAllowedTemp)
	{
		thrower("ERROR: Temperature is out of range\r\n");
	}
	else
	{
		// if it is in range, switch on cooler and set temp
		if (turnTemperatureControlOff == false)
		{
			flume.temperatureControlOn();
		}
		else
		{
			flume.temperatureControlOff();
		}
	}

	if (turnTemperatureControlOff == false)
	{
		try
		{
			DCAMERR err;
			err = dcamprop_setvalue(flume.hdcam, DCAM_IDPROP_SENSORTEMPERATURETARGET, runSettings.temperatureSetting);
			if (failed(err))
			{
				// Some camera states can temporarily reject setting target temperature.
				// Fall back to wrapper path without interrupting acquisition/program flow.
				flume.setTemperature(runSettings.temperatureSetting);
			}
		}
		catch (ChimeraError& err)
		{
			// Non-fatal for run startup; keep going and let periodic status display reflect actual camera temperature.
			OutputDebugStringA((std::string("Hamamatsu temperature set warning: ") + err.what() + "\n").c_str());
		}
	}
	else
	{
		thrower("Temperature Control has been turned off.\r\n");
	}
}

void HamamatsuCameraCore::setExposures()
{
	// Single exposure for all pictures (exposureTimes holds the same value once per picture); program it
	// once here when the camera is armed. Never reprogrammed per frame / per repetition.
	if (!runSettings.exposureTimes.empty())
	{
		try
		{
			flume.setSingleExposure(runSettings.exposureTimes[0]);
		}
		catch (ChimeraError& err)
		{
			errBox(std::string("ERROR: ") + err.what());
		}
	}
	else
	{
		thrower("ERROR: Invalid size for vector of exposure times, value of " + std::to_string(runSettings.exposureTimes.size()) + ".");
	}
}

void HamamatsuCameraCore::setImageParametersToCamera()
{
	// setImage(hBin, vBin, lBorder, rBorder, tBorder, bBorder): horizontal comes from left/right, vertical
	// from top/bottom. (These were previously passed scrambled.)
	flume.setImage(runSettings.imageSettings.horizontalBinning, runSettings.imageSettings.verticalBinning,
		runSettings.imageSettings.left, runSettings.imageSettings.right,
		runSettings.imageSettings.top, runSettings.imageSettings.bottom);
}

void HamamatsuCameraCore::setCameraMode()
{
	if (HAM_SAFEMODE)
	{
		return;
	}
	// Map the selected run mode to the camera's readout-speed property. Standard scan -> fastest
	// readout; Slow scan -> slowest readout (lower read noise).
	int32 readoutSpeed = (runSettings.acquisitionMode == static_cast<int>(HamamatsuRunModes::mode::Slow))
		? DCAMPROP_READOUTSPEED__SLOWEST
		: DCAMPROP_READOUTSPEED__FASTEST;
	flume.setReadoutSpeed(readoutSpeed);
}

void HamamatsuCameraCore::setCoolerMode()
{
	if (HAM_SAFEMODE)
	{
		return;
	}
	flume.setCoolerMode(runSettings.coolerMode);
}

void HamamatsuCameraCore::setFanMode()
{
	if (HAM_SAFEMODE)
	{
		return;
	}
	flume.setFanMode(runSettings.fanMode);
}

bool HamamatsuCameraCore::isRunning() const
{
	return cameraIsRunning;
}

bool HamamatsuCameraCore::isCalibrating() const
{
	return calibrating;
}

void HamamatsuCameraCore::setCalibrating(bool calibratingOption)
{
	calibrating = calibratingOption;
}

void HamamatsuCameraCore::setIsRunningState(bool state)
{
	cameraIsRunning = state;
}

HamamatsuRunSettings HamamatsuCameraCore::getHamamatsuRunSettings() const
{
	return runSettings;
}

HamamatsuTemperatureStatus HamamatsuCameraCore::getTemperature()
{
	HamamatsuTemperatureStatus status;
	status.temperature = runSettings.temperatureSetting;
	status.temperatureSetting = runSettings.temperatureSetting;
	status.msg = "Temperature read pending";
	status.colorCode = QColor(255, 215, 0); // Gold

	if (safemode || HAM_SAFEMODE)
	{
		status.msg = "Camera safemode: sensor temperature unavailable";
		status.colorCode = QColor(160, 160, 160);
		return status;
	}

	try
	{
		double sensorTemp = 0.0;
		flume.getTemperature(sensorTemp);
		status.temperature = static_cast<int>(sensorTemp);

		int delta = abs(status.temperature - status.temperatureSetting);
		if (delta <= 1)
		{
			status.msg = "Sensor temperature at target";
			status.colorCode = QColor(0, 128, 0);
		}
		else
		{
			status.msg = "Cooling to target temperature";
			status.colorCode = QColor(255, 165, 0);
		}
	}
	catch (ChimeraError& err)
	{
		status.msg = "Failed to read sensor temperature";
		status.hamamatsuRawMsg = err.what();
		status.colorCode = QColor(220, 20, 60);
	}

	return status;
}

atomGrid HamamatsuCameraCore::getMainAtomGrid()
{
	// Return the main atom grid
	atomGrid grid;
	return grid;
}

std::string HamamatsuCameraCore::getMostRecentDateString()
{
	// Return the most recent date string
	return "";
}

int HamamatsuCameraCore::getMostRecentFid()
{
	// Return the most recent frame ID
	return 0;
}

int HamamatsuCameraCore::getPicsPerRep() const
{
	return runSettings.picsPerRepetition;
}

ThreadsafeQueue<NormalImage>* HamamatsuCameraCore::getGrabberQueue()
{
	// Return pointer to the image queue used by the grabber thread
	// This should be created or managed by the camera thread
	static ThreadsafeQueue<NormalImage> grabberQueue;
	return &grabberQueue;
}

std::pair<int, int> HamamatsuCameraCore::getCurrentRepVarNumber(ULONGLONG pictureNumber) const
{
	// Repetition and (true, un-randomized) variation of a 0-based picture number, as the Andor code did.
	if (runSettings.picsPerRepetition == 0) {
		return { 0, 0 };
	}
	ULONGLONG shot = pictureNumber / runSettings.picsPerRepetition;  // repetition index across the whole run
	ULONGLONG reps = runSettings.repetitionsPerVariation > 0 ? runSettings.repetitionsPerVariation : 1;
	ULONGLONG vars = runSettings.totalVariations > 0 ? runSettings.totalVariations : 1;
	ULONGLONG rep, var;
	if (runSettings.repFirst) {
		// all repetitions of one variation, then the next variation
		var = shot / reps;
		rep = shot % reps;
	}
	else {
		// every variation once, then the next repetition
		rep = shot / vars;
		var = shot % vars;
	}
	// with Randomize Variations the n-th variation run is variationShuffleIndex[n]
	const auto& shuffle = runSettings.variationShuffleIndex;
	if (var < shuffle.size()) {
		var = shuffle[var];
	}
	return { int(rep), int(var) };
}

