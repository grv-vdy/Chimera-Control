#pragma once
// Launches the Python QM bridge (QM/chimera_qm, run with uv) and talks to it over a local TCP socket:
// one JSON object per line in each direction. See QM/chimera_qm/PROTOCOL.md for the commands.
#include <memory>
#include <string>
#include <QJsonObject>
#include <QProcess>
#include <QTcpSocket>

class QmBridgeClient {
	public:
		QmBridgeClient (bool safemode, std::string bridgeDir, std::string uvExe, unsigned short port);
		~QmBridgeClient ();
		QmBridgeClient (const QmBridgeClient&) = delete;
		QmBridgeClient& operator=(const QmBridgeClient&) = delete;

		// Connects to a bridge already listening on the port, or launches one and waits until it answers.
		// The first launch on a PC can take a minute (uv installs the Python environment). Throws on failure.
		void start (int timeoutMs = 120000);
		// Stops the bridge if this client launched it.
		void stop ();
		// Sends {"cmd": ..., ...} and returns the reply. Restarts the bridge if it died.
		// Throws ChimeraError if the bridge cannot be reached or replies {"ok": false, "error": ...}.
		QJsonObject request (const QJsonObject& req, int timeoutMs = 30000);
		bool isConnected () const;
		bool offline () const { return safemode; }
		std::string logPath () const;

	private:
		bool tryConnect (int timeoutMs);
		std::string logTail (int maxChars = 1500) const;

		const bool safemode;
		const std::string bridgeDir;
		const std::string uvExe;
		const unsigned short port;
		std::unique_ptr<QProcess> process;  // only set if this client launched the bridge
		QTcpSocket socket;
		QByteArray rxBuffer;
		unsigned nextId = 1;
};
