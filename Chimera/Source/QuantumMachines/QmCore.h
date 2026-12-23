#pragma once
// Quantum Machines OPX1000 core: owns the bridge client, reads/writes the QM_OPX section of a .Config and
// exposes the bridge commands (static values, check, run, status, abort) with C++ types.
//
// QM runs are independent of the NI experiment (F5): the QM window starts them itself, so this core is not
// part of the experiment thread's DeviceList.
#include "QmBridgeClient.h"
#include "QmStructures.h"
#include <QJsonObject>
#include <map>
#include <string>
#include <vector>

class ConfigStream;

class QmCore {
	public:
		QmCore (bool safemode, std::string bridgeDir, std::string uvExe, unsigned short port);
		QmCore (const QmCore&) = delete;
		QmCore& operator=(const QmCore&) = delete;

		static const std::string configDelim;
		std::string getDelim () const { return configDelim; }
		// Body of the QM_OPX section (between the delimiters), as used by ConfigSystem::stdGetFromConfig.
		QmSettings getSettingsFromConfig (ConfigStream& stream);
		static void writeSettings (ConfigStream& stream, const QmSettings& settings);

		// Launches / connects to the bridge (may take a minute the first time on a new PC).
		void connect ();
		bool offline () const { return bridge.offline (); }
		std::string bridgeLog () const { return bridge.logPath (); }

		// Channel list from QM/qm_hardware.json; cached after the first call.
		const std::vector<QmChannelInfo>& hardware (bool refresh = false);
		const QmChannelInfo& channel (const std::string& name);
		// Renames a channel in QM/qm_hardware.json (refused during a run). Its static value moves with it;
		// scripts that use the old name must be edited.
		void renameChannel (const std::string& oldName, const std::string& newName);
		// OPX address from qm_hardware.json (known once hardware() has been called)
		std::string opxHost () const { return host; }

		// Static values: applied immediately if no run is going, otherwise right after it. Returns how the bridge
		// applied them: "live" (written into the running hold program), "restart" (hold program restarted),
		// "after_run" (a run is going) or "offline" (QM_SAFEMODE).
		std::string setStatic (const std::map<std::string, QmStaticValue>& values);
		std::map<std::string, QmStaticValue> getStatic ();
		// All RF amplitudes, DC levels and digital outputs to 0; frequencies are kept.
		std::string zero ();
		bool isConnected () const { return bridge.isConnected (); }

		// shot: the JSON object described in PROTOCOL.md (built from the .qmScript by the QM window).
		QmCompileSummary check (const QJsonObject& shot);
		QmCompileSummary run (const QJsonObject& shot);
		// script: .qmScript text; variables: {name: value or [value per variation]} (parsed by the bridge)
		QmCompileSummary checkScript (const std::string& script, const QJsonObject& variables, unsigned reps);
		// repFirst: Chimera's 'repetition first' (all reps of a variation, then the next variation)
		QmCompileSummary runScript (const std::string& script, const QJsonObject& variables, unsigned reps,
								   bool repFirst);
		QmStatus status ();
		void abort ();

	private:
		QJsonObject staticToJson (const std::map<std::string, QmStaticValue>& values);
		static QmCompileSummary summaryFromJson (const QJsonObject& obj);
		void parseHardware (const QJsonObject& reply);

		QmBridgeClient bridge;
		std::vector<QmChannelInfo> channels;
		std::string host;
};
