#pragma once
// Shared types for the Quantum Machines (OPX1000) integration. See QM/chimera_qm/PROTOCOL.md.
#include <map>
#include <string>
#include <vector>

// One channel as described by QM/qm_hardware.json (returned by the bridge's "hardware" command).
struct QmChannelInfo {
	std::string name;
	std::string type;  // "rf", "rf_sticky", "dc" or "digital"
	unsigned fem = 0;
	unsigned port = 0;
	double frequencyMhz = 0;  // RF centre frequency (rf / rf_sticky)
	double minV = 0;  // allowed amplitude / voltage range (analog)
	double maxV = 0;
	bool isRf () const { return type == "rf" || type == "rf_sticky"; }
	bool isDc () const { return type == "dc"; }
	bool isDigital () const { return type == "digital"; }
};

// Static (manual) value of one channel - the QM counterpart of a TTL checkbox / DAC edit.
// RF: ampV + freqMhz (amplitude 0 = tone fully off); DC: valueV (volts at the device); digital: on.
struct QmStaticValue {
	double ampV = 0;
	double freqMhz = 0;
	double valueV = 0;
	bool on = false;
};

struct QmSettings {
	std::string scriptAddress;
	unsigned repetitions = 1;
	std::map<std::string, QmStaticValue> statics;  // keyed by lower-case channel name
};

// Bridge state as reported by "status".
struct QmStatus {
	std::string state;  // "idle", "holding", "running", "error" or "disconnected"
	unsigned runId = 0;
	long shotsDone = -1;  // -1 when unknown
	unsigned shotsTotal = 0;
	std::string message;
};

// Result of compiling a shot ("check" / "run").
struct QmCompileSummary {
	unsigned variations = 0;
	unsigned reps = 0;
	std::vector<double> shotMs;  // shot length per variation
	unsigned registers = 0;
	std::vector<std::string> warnings;
	bool executed = false;
	unsigned runId = 0;
};
