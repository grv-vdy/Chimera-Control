#include "stdafx.h"
#include "InExpCalControl.h"
#include <PrimaryWindows/IChimeraQtWindow.h>
#include <qcheckbox.h>
#include <qboxlayout.h>
#include <qlineedit.h>
#include <qtimer.h>
#include <boost/lexical_cast.hpp>

InExpCalControl::InExpCalControl(IChimeraQtWindow* parent)
	: parentWin(parent), timer(new QTimer(parent))
{
	// one shot: once due, it stays due until the Clockwork Manager has run the calibration queue
	timer->setSingleShot(true);
	parent->connect(timer, &QTimer::timeout, parent, [this]() {
		due = true;
		updateColor();
		parentWin->reportStatus("Clockwork calibration is due. The Clockwork Manager will run the "
			"calibration queue before its next run.\r\n");
		});
}

void InExpCalControl::initialize(IChimeraQtWindow* parent)
{
	auto configUpdate = [parent]() {parent->configUpdated(); };

	layout = new QHBoxLayout();
	layout->setContentsMargins(0, 0, 0, 0);
	inExpCalibrationButton = new QCheckBox("Clockwork Calibration?", parent);
	inExpCalibrationButton->setToolTip("When checked, the Clockwork Manager runs its saved calibration queue "
		"before its next run once this many minutes have passed since the last calibration.");
	parent->connect(inExpCalibrationButton, &QCheckBox::clicked, parent, configUpdate);
	// the user clicking the box: start or stop counting from now
	parent->connect(inExpCalibrationButton, &QCheckBox::clicked, parent, [this](bool checked) {
		checked ? startTimer() : stopTimer();
		});

	inExpCalibrationDurationEdit = new QLineEdit("10.0", parent);
	parent->connect(inExpCalibrationDurationEdit, &QLineEdit::returnPressed, parent, [this]() {
		double interval;
		if (!readInterval(interval)) {
			errBox("Bad value for calibration interval value");
			return;
		}
		if (inExpCalibrationButton->isChecked() && !due) {
			startTimer();
		}
		});
	layout->addWidget(inExpCalibrationButton, 0);
	layout->addWidget(new QLabel("Every "), 0);
	layout->addWidget(inExpCalibrationDurationEdit, 0);
	layout->addWidget(new QLabel("min."), 0);
	layout->addStretch(1);
	updateColor();
}

bool InExpCalControl::readInterval(double& minutes)
{
	try {
		minutes = boost::lexical_cast<double>(str(inExpCalibrationDurationEdit->text()));
	}
	catch (boost::bad_lexical_cast&) {
		return false;
	}
	return minutes > 0;
}

void InExpCalControl::startTimer()
{
	double interval = 10.0;
	if (!readInterval(interval)) {
		interval = 10.0;
		inExpCalibrationDurationEdit->setText("10.0");
	}
	due = false;
	timer->start(int(interval * 60 * 1000));
	updateColor();
}

void InExpCalControl::stopTimer()
{
	timer->stop();
	due = false;
	updateColor();
}

void InExpCalControl::restart()
{
	if (inExpCalibrationButton->isChecked()) {
		startTimer();
	}
	else {
		stopTimer();
	}
}

void InExpCalControl::setFromConfig(bool enabled, double intervalMinutes)
{
	double oldInterval = -1;
	bool intervalChanged = !readInterval(oldInterval) || fabs(oldInterval - intervalMinutes) > 1e-9;
	inExpCalibrationDurationEdit->setText(qstr(intervalMinutes, 2));
	inExpCalibrationButton->setChecked(enabled);
	if (!enabled) {
		stopTimer();
	}
	// The Clockwork Manager opens a config before every run, so only (re)start the timer when it
	// is not already counting or due, or when the interval itself changed.
	else if (!due && (!timer->isActive() || intervalChanged)) {
		startTimer();
	}
	updateColor();
}

void InExpCalControl::updateColor()
{
	if (inExpCalibrationButton == nullptr) {
		return;
	}
	if (!inExpCalibrationButton->isChecked()) {
		inExpCalibrationButton->setStyleSheet("QCheckBox { background-color: rgb(240,240,240) }");
	}
	else if (due) {
		inExpCalibrationButton->setStyleSheet("QCheckBox { background-color: orange }");
	}
	else {
		inExpCalibrationButton->setStyleSheet("QCheckBox { background-color: chartreuse }");
	}
}
