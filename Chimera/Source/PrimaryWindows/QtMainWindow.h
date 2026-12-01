#pragma once

#include <QMainWindow>
#include <QTimer>
#include "ConfigurationSystems/ProfileIndicator.h"
#include "ConfigurationSystems/profileSettings.h"
#include "ExperimentThread/ExperimentThreadInput.h"
#include "IChimeraQtWindow.h"
#include "ConfigurationSystems/ConfigSystem.h"
#include "MiscellaneousExperimentOptions/DebugOptionsControl.h"
#include "MiscellaneousExperimentOptions/MainOptionsControl.h"
#include "ExperimentMonitoringAndStatus/StatusControl.h"
#include "ExperimentMonitoringAndStatus/StatusIndicator.h"
#include "ExperimentMonitoringAndStatus/TemperatureMonitor.h"
#include "ConfigurationSystems/MasterConfiguration.h"
#include "MiscellaneousExperimentOptions/Repetitions.h"
#include "DataLogging/DataLogger.h"
#include "ConfigurationSystems/NoteSystem.h"
#include "ConfigurationSystems/profileSettings.h"
// NOTE: TCP Server is currently NOT USED - Commenting out for future cleanup
#include <ExternalController/TCPServerSystem.h>
#include <ExternalController/CommandModulator.h>
#include "GeneralUtilityFunctions/commonFunctions.h"
#include "GeneralObjects/RunInfo.h"
#include <AnalogInput/calInfo.h>
#include <string>
#include <vector>
#include <future>

namespace Ui {
    class QtMainWindow;
} 

class QtMainWindow : public IChimeraQtWindow{
    Q_OBJECT
		 
    public:
		explicit QtMainWindow ();
		~QtMainWindow () {};
		bool expIsRunning ();
		void initializeWidgets ();
		void showHardwareStatus ();

		void fillExpDeviceList (DeviceList& list);

		void onAutoCalFin (QString msg, profileSettings finishedConfig);
		void setStyleSheets ();
		//
		void loadCameraCalSettings (ExperimentThreadInput* input);
		void handlePauseToggle ();
		DeviceList getDevices ();
		// auxiliary functions used by the window.
		void setNotes (std::string notes);
		void fillMasterThreadInput (ExperimentThreadInput* input) override;
		void fillMotInput (ExperimentThreadInput* input);

		void startExperimentThread (ExperimentThreadInput* input);
				
		std::string getNotes ();
		profileSettings getProfileSettings ();
		debugInfo getDebuggingOptions ();
		mainOptions getMainOptions ();

		void checkProfileSave ();
		void updateConfigurationSavedStatus (bool status);

		void setDebuggingOptions (debugInfo options);
		void addTimebar (std::string whichStatus);
		void setShortStatus (std::string text);
		void changeShortStatusColor (std::string color);
		void changeBoxColor (std::string sysDelim, std::string color);
		void windowSaveConfig (ConfigStream& saveFile);
		void windowOpenConfig (ConfigStream& configFile);
		void abortMasterThread ();
		std::string getSystemStatusString ();
		bool masterIsRunning ();
		RunInfo getRunInfo();
		void handleFinishText ();
		unsigned getRepNumber ();
		void logParams (DataLogger* logger, ExperimentThreadInput* input);
		DataLogger& getLogger();
		bool experimentIsPaused ();
		void notifyConfigUpdate ();

		void handleMasterConfigSave (std::stringstream& configStream);
		void handleMasterConfigOpen (ConfigStream& configStream);
		bool autoF5_AfterFinish = false;
		unsigned getAutoCalNumber ();

		QThread* getExpThread();
		ExpThreadWorker* getExpThreadWorker();

		// Clockwork Manager calibration queue
		bool clockworkCalibrationDue ();
		// lock every Chimera window while the Clockwork Manager runs its calibration queue; the
		// TCP commands the Clockwork Manager sends still work. Unlocking clears due and restarts the timer.
		void setClockworkCalibrationLock (bool locked);
		bool clockworkCalibrationLocked () const { return calLockWindow != nullptr; }
		// manual runs (F5): Chimera asks the idle Clockwork Manager to run the calibration queue on the
		// current config, and starts the run once the Clockwork Manager unlocks Chimera
		bool clockworkManagerReady ();
		void requestClockworkCalibration ();
		// answers the Clockwork Manager's poll; returns true (and the config file) if a calibration was requested
		bool takeClockworkCalibrationRequest (std::string& configPath);
	public Q_SLOTS:
		void pauseExperiment();
		void handleColorboxUpdate (QString color, QString systemDelim);
		void handleNotification (QString txt, unsigned level=0);
		void onRepProgress (unsigned int repNum);
		void onErrorMessage (QString errMessage, unsigned level=0);
		void onNormalFinish (QString finMsg, profileSettings finishedProfile );
		void onFatalError (QString finMsg);

    private:
        Ui::QtMainWindow* ui;

		chronoTimes startupTimes;
		chronoTime* programStartTime;
		// members that have gui elements
		ConfigSystem profile;
		MasterConfiguration masterConfig;
		NoteSystem notes;
		// NOTE: TCP Server is currently NOT USED
		TCPServerSystem tcpServer;
		DebugOptionsControl debugger;
		Repetitions repetitionControl;
		MainOptionsControl mainOptsCtrl;
		StatusControl mainStatus;
		StatusControl errorStatus;
		StatusIndicator shortStatus;

		TemperatureMonitor tempMonitor;
		DataLogger logger;

		ExpThreadWorker* expWorker = nullptr;
		QThread* expThread = nullptr;
		std::atomic<bool> experimentIsRunning = false;

		RunInfo systemRunningInfo;
		//
		friend void commonFunctions::handleCommonMessage (int msgID, IChimeraQtWindow* win);
		friend class CommandModulator;
		unsigned autoCalNum = 0;
		QWidget* calLockWindow = nullptr;
		bool calibrationRequested = false;  // waiting for the Clockwork Manager to pick up the request
		bool startAfterCalibration = false;  // a manual run waits for the calibration queue
		std::chrono::steady_clock::time_point lastClockworkPoll{};

};

