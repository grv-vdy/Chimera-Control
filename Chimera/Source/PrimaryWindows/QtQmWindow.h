#pragma once
// Quantum Machines (OPX1000) window: the .qmScript editor with its own run controls, and the static outputs.
// QM runs are independent of the NI experiment (F5): Run here compiles the script with every variation of the
// parameter table into one QUA program and runs it once x repetitions. The window adds nothing to the NI device list.
#include "IChimeraQtWindow.h"
#include <QuantumMachines/QmCore.h>
#include <QuantumMachines/QmStaticSystem.h>
#include <QuantumMachines/QmStructures.h>
#include <Scripts/Script.h>
#include <QJsonObject>

class QLabel;
class QPushButton;
class QTimer;

class QtQmWindow : public IChimeraQtWindow {
	Q_OBJECT
	public:
		explicit QtQmWindow (QWidget* parent = nullptr);
		~QtQmWindow ();
		void initializeWidgets () override;
		void windowOpenConfig (ConfigStream& configFile) override;
		void windowSaveConfig (ConfigStream& newFile) override;
		void fillExpDeviceList (DeviceList& list) override;
		void fillMasterThreadInput (ExperimentThreadInput* input) override;
		std::string getSystemStatusString ();
		QmCore& getCore () { return core; }
		// F6 / Shift+F6 from any Chimera window
		void runQm () { checkOrRun (true); }
		void abortQm () { abortRun (); }

	private:
		void newScript ();
		void openScript ();
		void saveScript ();
		void saveScriptAs ();
		void checkOrRun (bool run);
		void abortRun ();
		void updateRunStatus ();
		void updateHighlighting ();
		// Parameter table (config + global) -> {name: value, or [value per variation]}; nVariations is set.
		QJsonObject collectVariables (unsigned& nVariations);

		QmCore core;
		QmStaticSystem staticSys;
		Script qmScript;
		QmSettings settings;
		QPushButton* checkButton = nullptr;
		QPushButton* runButton = nullptr;
		QPushButton* abortButton = nullptr;
		QLabel* runLabel = nullptr;
		QTimer* runTimer = nullptr;
		unsigned watchedRun = 0;
		// layout of the watched run, to turn shots done into the current variation / repetition
		unsigned runVariations = 1;
		unsigned runReps = 1;
		bool runRepFirst = true;
};
