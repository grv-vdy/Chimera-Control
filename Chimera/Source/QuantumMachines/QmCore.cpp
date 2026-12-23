#include "stdafx.h"
#include "QmCore.h"
#include <ConfigurationSystems/ConfigStream.h>
#include <GeneralUtilityFunctions/Thrower.h>
#include <QJsonArray>
#include <algorithm>

const std::string QmCore::configDelim = "QM_OPX";

QmCore::QmCore (bool safemode, std::string bridgeDir, std::string uvExe, unsigned short port)
	: bridge (safemode, bridgeDir, uvExe, port) {}

/*
QM_OPX
/ *Script Address:* / C:/.../tweezerloading.qmScript
/ *Repetitions:* / 10
/ *Static Channels:* / 22
/ *name ampV freqMHz valueV on* /
blue2dmot 0.2 192 0 0
...
END_QM_OPX
*/
QmSettings QmCore::getSettingsFromConfig (ConfigStream& stream) {
	QmSettings settings;
	stream >> settings.scriptAddress;
	stream >> settings.repetitions;
	unsigned count = 0;
	stream >> count;
	for (unsigned i = 0; i < count; i++) {
		std::string name;
		QmStaticValue v;
		stream >> name >> v.ampV >> v.freqMhz >> v.valueV >> v.on;
		std::transform (name.begin (), name.end (), name.begin (), ::tolower);
		settings.statics[name] = v;
	}
	return settings;
}

void QmCore::writeSettings (ConfigStream& stream, const QmSettings& settings) {
	stream << configDelim << "\n";
	stream << "/*Script Address:*/ " << settings.scriptAddress << "\n";
	stream << "/*Repetitions:*/ " << settings.repetitions << "\n";
	stream << "/*Static Channels:*/ " << settings.statics.size () << "\n";
	stream << "/*name ampV freqMHz valueV on*/\n";
	for (const auto& [name, v] : settings.statics) {
		stream << name << " " << v.ampV << " " << v.freqMhz << " " << v.valueV << " " << v.on << "\n";
	}
	stream << "END_" + configDelim << "\n";
}

void QmCore::connect () {
	bridge.start ();
}

const std::vector<QmChannelInfo>& QmCore::hardware (bool refresh) {
	if (!channels.empty () && !refresh) {
		return channels;
	}
	parseHardware (bridge.request ({ {"cmd", refresh ? "reload_hardware" : "hardware"} }));
	return channels;
}

void QmCore::renameChannel (const std::string& oldName, const std::string& newName) {
	parseHardware (bridge.request ({ {"cmd", "rename_channel"}, {"old", QString::fromStdString (oldName)},
									 {"new", QString::fromStdString (newName)} }, 60000));
}

void QmCore::parseHardware (const QJsonObject& reply) {
	std::vector<QmChannelInfo> out;
	for (const auto& item : reply["channels"].toArray ()) {
		QJsonObject c = item.toObject ();
		QmChannelInfo info;
		info.name = c["name"].toString ().toStdString ();
		info.type = c["type"].toString ().toStdString ();
		info.fem = c["fem"].toInt ();
		info.port = c["port"].toInt ();
		info.frequencyMhz = c["frequency_mhz"].toDouble ();
		info.minV = c["min_v"].toDouble ();
		info.maxV = c["max_v"].toDouble ();
		out.push_back (info);
	}
	channels = out;
	host = reply["host"].toString ().toStdString ();
}

const QmChannelInfo& QmCore::channel (const std::string& name) {
	for (const auto& c : hardware ()) {
		if (c.name == name) {
			return c;
		}
	}
	thrower ("Unknown QM channel \"" + name + "\" (not in QM/qm_hardware.json)");
}

QJsonObject QmCore::staticToJson (const std::map<std::string, QmStaticValue>& values) {
	QJsonObject chans;
	for (const auto& [name, v] : values) {
		const auto& info = channel (name);
		QJsonObject spec;
		if (info.isRf ()) {
			spec["amp"] = v.ampV;
			spec["freq"] = v.freqMhz;
		}
		else if (info.isDc ()) {
			spec["v"] = v.valueV;
		}
		else {
			spec["on"] = v.on;
		}
		chans[QString::fromStdString (name)] = spec;
	}
	return chans;
}

std::string QmCore::setStatic (const std::map<std::string, QmStaticValue>& values) {
	QJsonObject reply = bridge.request ({ {"cmd", "set_static"}, {"channels", staticToJson (values)} }, 60000);
	return reply["applied"].toString ().toStdString ();
}

std::map<std::string, QmStaticValue> QmCore::getStatic () {
	QJsonObject reply = bridge.request ({ {"cmd", "get_static"} });
	std::map<std::string, QmStaticValue> out;
	QJsonObject st = reply["static"].toObject ();
	for (auto it = st.begin (); it != st.end (); ++it) {
		QJsonObject s = it.value ().toObject ();
		QmStaticValue v;
		v.ampV = s["amp"].toDouble ();
		v.freqMhz = s["freq"].toDouble ();
		v.valueV = s["v"].toDouble ();
		v.on = s["on"].toBool ();
		out[it.key ().toStdString ()] = v;
	}
	return out;
}

std::string QmCore::zero () {
	QJsonObject reply = bridge.request ({ {"cmd", "zero"} }, 60000);
	return reply["applied"].toString ().toStdString ();
}

QmCompileSummary QmCore::summaryFromJson (const QJsonObject& obj) {
	QmCompileSummary s;
	s.variations = obj["variations"].toInt ();
	s.reps = obj["reps"].toInt ();
	for (const auto& v : obj["shot_ms"].toArray ()) {
		s.shotMs.push_back (v.toDouble ());
	}
	s.registers = obj["registers"].toInt ();
	for (const auto& w : obj["warnings"].toArray ()) {
		s.warnings.push_back (w.toString ().toStdString ());
	}
	s.executed = obj["executed"].toBool ();
	s.runId = obj["run_id"].toInt ();
	return s;
}

QmCompileSummary QmCore::check (const QJsonObject& shot) {
	return summaryFromJson (bridge.request ({ {"cmd", "check"}, {"shot", shot} }, 120000));
}

QmCompileSummary QmCore::run (const QJsonObject& shot) {
	return summaryFromJson (bridge.request ({ {"cmd", "run"}, {"shot", shot} }, 120000));
}

QmCompileSummary QmCore::checkScript (const std::string& script, const QJsonObject& variables, unsigned reps) {
	return summaryFromJson (bridge.request ({ {"cmd", "check"}, {"script", QString::fromStdString (script)},
		{"variables", variables}, {"reps", static_cast<int>(reps)} }, 120000));
}

QmCompileSummary QmCore::runScript (const std::string& script, const QJsonObject& variables, unsigned reps,
									   bool repFirst) {
	return summaryFromJson (bridge.request ({ {"cmd", "run"}, {"script", QString::fromStdString (script)},
		{"variables", variables}, {"reps", static_cast<int>(reps)}, {"rep_first", repFirst} }, 120000));
}

QmStatus QmCore::status () {
	QmStatus st;
	if (!bridge.isConnected ()) {
		st.state = "disconnected";
		return st;
	}
	QJsonObject reply = bridge.request ({ {"cmd", "status"} }, 5000);
	st.state = reply["state"].toString ().toStdString ();
	st.runId = reply["run_id"].toInt ();
	st.shotsDone = reply["shots_done"].isNull () ? -1 : reply["shots_done"].toInt ();
	st.shotsTotal = reply["shots_total"].toInt ();
	st.message = reply["message"].toString ().toStdString ();
	return st;
}

void QmCore::abort () {
	bridge.request ({ {"cmd", "abort"} });
}
