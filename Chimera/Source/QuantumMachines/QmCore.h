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

		// Static values: applied immediately if no run is going, otherwise right after it.
		void setStatic (const std::map<std::string, QmStaticValue>& values);
		std::map<std::string, QmStaticValue> getStatic ();
		void zero ();

		// shot: the JSON object described in PROTOCOL.md (built from the .qmScript by the QM window).
		QmCompileSummary check (const QJsonObject& shot);
		QmCompileSummary run (const QJsonObject& shot);
		QmStatus status ();
		void abort ();

	private:
		QJsonObject staticToJson (const std::map<std::string, QmStaticValue>& values);
		static QmCompileSummary summaryFromJson (const QJsonObject& obj);

		QmBridgeClient bridge;
		std::vector<QmChannelInfo> channels;
};
