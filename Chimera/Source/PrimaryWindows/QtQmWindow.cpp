#include "stdafx.h"
#include "QtQmWindow.h"
#include "QtMainWindow.h"
#include "QtAuxiliaryWindow.h"
#include <ConfigurationSystems/ConfigSystem.h>
#include <ExcessDialogs/openWithExplorer.h>
#include <ExcessDialogs/saveWithExplorer.h>
#include <ExperimentMonitoringAndStatus/ColorBox.h>
#include <LowLevel/constants.h>
#include <ParameterSystem/ParameterSystem.h>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

QtQmWindow::QtQmWindow (QWidget* parent) : IChimeraQtWindow (parent),
	core (QM_SAFEMODE, QM_BRIDGE_DIR, QM_UV_EXE, QM_BRIDGE_PORT),
	staticSys (this, core),
	qmScript (this) {
	setWindowTitle ("QM OPX Window");
}

QtQmWindow::~QtQmWindow () {}

void QtQmWindow::initializeWidgets () {
	statBox = new ColorBox (this, mainWin->getDevices ());
	QWidget* centralWidget = new QWidget (this);
	setCentralWidget (centralWidget);
	auto* layout = new QHBoxLayout (centralWidget);
	layout->setContentsMargins (2, 2, 2, 2);

	/// left: script + its own run controls
	auto* left = new QVBoxLayout ();
	auto* fileRow = new QHBoxLayout ();
	auto addButton = [this](QHBoxLayout* row, QString text, QString tip, auto fn) {
		auto* b = new QPushButton (text, this);
		b->setToolTip (tip);
		connect (b, &QPushButton::released, this, fn);
		row->addWidget (b);
		return b;
	};
	addButton (fileRow, "New", "New QM script", [this]() { newScript (); });
	addButton (fileRow, "Open...", "Open a .qmScript", [this]() { openScript (); });
	addButton (fileRow, "Save", "Save the QM script", [this]() { saveScript (); });
	addButton (fileRow, "Save As...", "Save the QM script under a new name", [this]() { saveScriptAs (); });
	fileRow->addStretch (1);
	left->addLayout (fileRow);

	auto* runRow = new QHBoxLayout ();
	checkButton = addButton (runRow, "Check", "Compile the script with every variation, without running it",
							 [this]() { checkOrRun (false); });
	runButton = addButton (runRow, "Run QM (F6)", "Run on the OPX (F6 from any window): every variation of the parameter "
						   "table x the main window's repetitions, once. Independent of the NI experiment (F5).",
						   [this]() { checkOrRun (true); });
	abortButton = addButton (runRow, "Abort QM (Shift+F6)", "Stop the QM run; outputs go back to the static values",
							 [this]() { abortRun (); });
	runRow->addWidget (new QLabel ("Repetitions and repetition-first come from the main window.", this));
	runRow->addStretch (1);
	left->addLayout (runRow);

	runLabel = new QLabel ("", this);
	runLabel->setWordWrap (true);
	runLabel->setTextInteractionFlags (Qt::TextSelectableByMouse);
	left->addWidget (runLabel);

	qmScript.initialize (this, "QM", "QM SCRIPT");
	left->addWidget (&qmScript, 1);
	layout->addLayout (left, 0);

	/// right: static outputs
	staticSys.initialize ();
	staticSys.onHardwareChanged = [this]() { updateHighlighting (); };
	layout->addWidget (&staticSys, 1);

	runTimer = new QTimer (this);
	connect (runTimer, &QTimer::timeout, [this]() { updateRunStatus (); });

	// Start the bridge once the windows are up (the first start on a new PC installs Python and can take a minute).
	QTimer::singleShot (0, this, [this]() {
		staticSys.connectBridge ();
		updateHighlighting ();
	});
}

/// script files (same behaviour as the other script controls)
void QtQmWindow::newScript () {
	try {
		qmScript.checkSave (mainWin->getProfileSettings ().configLocation, mainWin->getRunInfo ());
		qmScript.newScript ();
		configUpdated ();
		qmScript.updateScriptNameText (mainWin->getProfileSettings ().configLocation);
	}
	catch (ChimeraError& err) {
		reportErr (err.qtrace ());
	}
}

void QtQmWindow::openScript () {
	try {
		auto loc = mainWin->getProfileSettings ().configLocation;
		qmScript.checkSave (loc, mainWin->getRunInfo ());
		std::string name = openWithExplorer (this, Script::QM_SCRIPT_EXTENSION, CONFIGURATION_PATH);
		qmScript.openParentScript (name, loc, mainWin->getRunInfo ());
		configUpdated ();
		qmScript.updateScriptNameText (loc);
		updateHighlighting ();
	}
	catch (ChimeraError& err) {
		reportErr ("Open QM script failed: " + err.qtrace () + "\r\n");
	}
}

void QtQmWindow::saveScript () {
	try {
		qmScript.saveScript (mainWin->getProfileSettings ().configLocation, mainWin->getRunInfo ());
		qmScript.updateScriptNameText (mainWin->getProfileSettings ().configLocation);
	}
	catch (ChimeraError& err) {
		reportErr ("Save QM script failed: " + err.qtrace () + "\r\n");
	}
}

void QtQmWindow::saveScriptAs () {
	try {
		std::string ext = qmScript.getExtension ();
		std::string address = saveWithExplorer (this, ext.substr (1), mainWin->getProfileSettings ());
		qmScript.saveScriptAs (address, mainWin->getRunInfo ());
		configUpdated ();
		qmScript.updateScriptNameText (mainWin->getProfileSettings ().configLocation);
	}
	catch (ChimeraError& err) {
		reportErr ("Save QM script failed: " + err.qtrace () + "\r\n");
	}
}

void QtQmWindow::updateHighlighting () {
	try {
		if (core.isConnected ()) {
			std::vector<std::string> names;
			for (const auto& c : core.hardware ()) {
				names.push_back (c.name);
			}
			qmScript.highlighter->setQmChannelNames (names);
		}
		qmScript.highlighter->setGlobalParams (auxWin->getGlobalParams ());
		qmScript.highlighter->setOtherParams (auxWin->getConfigParams ());
		qmScript.highlighter->setLocalParams (qmScript.getLocalParams ());
		qmScript.highlighter->rehighlight ();
	}
	catch (ChimeraError&) {}
}

/// runs
QJsonObject QtQmWindow::collectVariables (unsigned& nVariations) {
	auto configParams = auxWin->getConfigParams ();
	auto globalParams = auxWin->getGlobalParams ();
	auto params = ParameterSystem::combineParams (configParams, globalParams);
	nVariations = 1;
	QJsonObject vars;
	if (params.empty ()) {
		return vars;
	}
	// same table, same ranges as an NI run; never shuffled (the QM program runs the variations in order)
	ParameterSystem::generateKey (params, false, auxWin->getConfigRangeInfo ());
	for (const auto& p : params) {
		if (p.keyValues.empty ()) {
			continue;
		}
		nVariations = std::max<unsigned> (nVariations, p.keyValues.size ());
		bool varies = std::any_of (p.keyValues.begin (), p.keyValues.end (),
								   [&](double v) { return v != p.keyValues.front (); });
		QString name = QString::fromStdString (p.name).toLower ();
		if (varies) {
			QJsonArray values;
			for (double v : p.keyValues) {
				values.append (v);
			}
			vars[name] = values;
		}
		else {
			vars[name] = p.keyValues.front ();
		}
	}
	return vars;
}

void QtQmWindow::checkOrRun (bool run) {
	updateHighlighting ();
	std::string text = qmScript.getScriptText ();
	if (text.find_first_not_of (" \t\r\n") == std::string::npos) {
		runLabel->setText ("The QM script is empty.");
		return;
	}
	try {
		if (!core.isConnected ()) {
			staticSys.connectBridge ();
		}
		unsigned nVar = 1;
		QJsonObject vars = collectVariables (nVar);
		unsigned reps = std::max (1u, mainWin->getRepNumber ());
		auto opts = mainWin->getMainOptions ();
		runLabel->setText (run ? "compiling and starting the QM run..." : "compiling...");
		runLabel->repaint ();
		QmCompileSummary s = run ? core.runScript (text, vars, reps, opts.repetitionFirst)
								 : core.checkScript (text, vars, reps);
		double maxMs = s.shotMs.empty () ? 0 : *std::max_element (s.shotMs.begin (), s.shotMs.end ());
		double totalS = 0;
		for (double ms : s.shotMs) {
			totalS += ms * s.reps / 1000.0;
		}
		QString msg = QString ("%1 %2 variation(s) x %3 rep(s), shot %4 ms%5, %6 swept register(s), ~%7 s total")
			.arg (run ? (s.executed ? "Running:" : "Compiled (bridge offline, not executed):") : "OK:")
			.arg (s.variations).arg (s.reps).arg (maxMs, 0, 'f', 3)
			.arg (s.shotMs.size () > 1 ? " (longest)" : "").arg (s.registers).arg (totalS, 0, 'f', 1);
		if (run) {
			msg += opts.repetitionFirst ? " (repetition first)" : " (variation first)";
		}
		if (opts.randomizeVariations) {
			msg += "\nnote: 'randomize variations' is on in the main window; QM runs the variations in order.";
		}
		for (const auto& w : s.warnings) {
			msg += "\nwarning: " + QString::fromStdString (w);
		}
		runLabel->setText (msg);
		if (run && s.executed) {
			watchedRun = s.runId;
			runVariations = std::max (1u, s.variations);
			runReps = std::max (1u, s.reps);
			runRepFirst = opts.repetitionFirst;
			mainWin->onRepProgress (0);
			runTimer->start (500);
			reportStatus (qstr ("QM run " + str (s.runId) + " started: " + str (s.variations) + " variation(s) x "
								+ str (s.reps) + " rep(s)\r\n"));
		}
	}
	catch (ChimeraError& err) {
		runLabel->setText ("QM " + QString (run ? "run" : "check") + " failed:\n" + err.qtrace ());
		reportErr ("QM " + QString (run ? "run" : "check") + " failed: " + err.qtrace () + "\r\n");
	}
}

void QtQmWindow::abortRun () {
	try {
		core.abort ();
		runLabel->setText ("QM run aborted; outputs back to the static values.");
		runTimer->stop ();
	}
	catch (ChimeraError& err) {
		reportErr ("QM abort failed: " + err.qtrace () + "\r\n");
	}
}

void QtQmWindow::updateRunStatus () {
	try {
		QmStatus st = core.status ();
		if (st.runId != watchedRun) {
			runTimer->stop ();
			return;
		}
		if (st.state == "running") {
			QString text = QString ("QM run %1: %2 / %3 shots").arg (st.runId)
				.arg (st.shotsDone < 0 ? QString ("?") : QString::number (st.shotsDone)).arg (st.shotsTotal);
			if (st.shotsDone >= 0 && static_cast<unsigned>(st.shotsDone) < runVariations * runReps) {
				// the shot in progress, numbered from 1 like the NI run
				unsigned done = static_cast<unsigned>(st.shotsDone);
				unsigned var = runRepFirst ? done / runReps : done % runVariations;
				unsigned rep = runRepFirst ? done % runReps : done / runVariations;
				text += QString (" | variation %1 / %2, repetition %3 / %4").arg (var + 1).arg (runVariations)
					.arg (rep + 1).arg (runReps);
				mainWin->onRepProgress (rep + 1);
			}
			runLabel->setText (text);
		}
		else {
			runTimer->stop ();
			runLabel->setText (QString::fromStdString (st.message.empty () ? "QM run finished." : st.message));
			reportStatus (qstr ("QM: " + (st.message.empty () ? "run finished" : st.message) + "\r\n"));
		}
	}
	catch (ChimeraError& err) {
		runTimer->stop ();
		runLabel->setText ("Lost the QM run status: " + err.qtrace ());
	}
}

/// configuration
void QtQmWindow::windowOpenConfig (ConfigStream& configFile) {
	if (!ConfigSystem::sectionExists (configFile, core.getDelim ())) {
		// configuration from before the QM integration: keep the current QM values
		return;
	}
	try {
		ConfigSystem::stdGetFromConfig (configFile, core, settings, Version ("1.0"));
		if (settings.scriptAddress != "" && settings.scriptAddress != ConfigStream::emptyStringTxt) {
			try {
				qmScript.openParentScript (settings.scriptAddress, mainWin->getProfileSettings ().configLocation,
										   mainWin->getRunInfo (), false);
				qmScript.updateScriptNameText (mainWin->getProfileSettings ().configLocation);
			}
			catch (ChimeraError& err) {
				reportErr ("QM: could not open the configuration's QM script: " + err.qtrace () + "\r\n");
			}
		}
		staticSys.setValues (settings.statics);
		updateHighlighting ();
	}
	catch (ChimeraError& err) {
		reportErr (qstr ("Failed to open the QM_OPX section of the configuration: " + err.trace () + "\r\n"));
	}
}

void QtQmWindow::windowSaveConfig (ConfigStream& newFile) {
	auto values = staticSys.getValues ();
	if (!values.empty ()) {  // bridge never connected: keep the values from the opened config
		settings.statics = values;
	}
	settings.scriptAddress = qmScript.getScriptPathAndName ();
	settings.repetitions = mainWin->getRepNumber ();  // informational: QM runs use the main window's repetitions
	QmCore::writeSettings (newFile, settings);
}

void QtQmWindow::fillExpDeviceList (DeviceList& list) {}

void QtQmWindow::fillMasterThreadInput (ExperimentThreadInput* input) {}

std::string QtQmWindow::getSystemStatusString () {
	return staticSys.statusString ();
}
