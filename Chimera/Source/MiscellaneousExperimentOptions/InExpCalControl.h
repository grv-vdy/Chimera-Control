#pragma once
#include <atomic>

class IChimeraQtWindow;
class QTimer;
class QCheckBox;
class QLineEdit;
class QHBoxLayout;

// Timer for the Clockwork Manager calibration queue.
// When enabled, the calibration becomes "due" every N minutes. Chimera does not calibrate by itself:
// the Clockwork Manager asks Chimera (TCP "Is-Calibration-Due?") before each queued run and, if due,
// runs its saved calibration queue first, then tells Chimera it is done ("End-Calibration-Lock"),
// which clears the due flag and restarts the timer.
class InExpCalControl
{
public:
	InExpCalControl& operator=(const InExpCalControl&) = delete;
	InExpCalControl(const InExpCalControl&) = delete;
	InExpCalControl(IChimeraQtWindow* parent);
	void initialize(IChimeraQtWindow* parent);

	bool isDue() const { return due; }
	// the calibration queue finished: clear due and start counting the interval again
	void restart();
	// apply the setting from an opened config without resetting a timer that is already counting
	void setFromConfig(bool enabled, double intervalMinutes);
private:
	bool readInterval(double& minutes);
	void startTimer();
	void stopTimer();
	void updateColor();

	IChimeraQtWindow* parentWin = nullptr;
	std::atomic<bool> due = false;
	QTimer* timer = nullptr;

	QCheckBox* inExpCalibrationButton = nullptr;
	QLineEdit* inExpCalibrationDurationEdit = nullptr;
	QHBoxLayout* layout = nullptr;

	friend class MainOptionsControl;
};
