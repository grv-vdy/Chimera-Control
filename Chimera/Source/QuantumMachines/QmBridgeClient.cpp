#include "stdafx.h"
#include "QmBridgeClient.h"
#include <GeneralUtilityFunctions/Thrower.h>
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QFile>
#include <QJsonDocument>
#include <QProcessEnvironment>
#include <QThread>

QmBridgeClient::QmBridgeClient (bool safemode_, std::string bridgeDir_, std::string uvExe_, unsigned short port_)
	: safemode (safemode_), bridgeDir (bridgeDir_), uvExe (uvExe_), port (port_) {}

QmBridgeClient::~QmBridgeClient () {
	try {
		stop ();
	}
	catch (...) {}
}

std::string QmBridgeClient::logPath () const {
	return bridgeDir + "/bridge.log";
}

std::string QmBridgeClient::logTail (int maxChars) const {
	QFile f (QString::fromStdString (logPath ()));
	if (!f.open (QIODevice::ReadOnly)) {
		return "";
	}
	QByteArray all = f.readAll ();
	return all.right (maxChars).toStdString ();
}

bool QmBridgeClient::isConnected () const {
	return socket.state () == QAbstractSocket::ConnectedState;
}

bool QmBridgeClient::tryConnect (int timeoutMs) {
	if (isConnected ()) {
		return true;
	}
	socket.abort ();
	rxBuffer.clear ();
	socket.connectToHost ("127.0.0.1", port);
	return socket.waitForConnected (timeoutMs);
}

void QmBridgeClient::start (int timeoutMs) {
	if (tryConnect (300)) {
		// A bridge is already running (started by hand or left by an earlier Chimera). Keep it only if it is in
		// the mode QM_SAFEMODE asks for; otherwise stop it and launch the right one.
		bool keep = true;
		try {
			QJsonObject ping = request ({ {"cmd", "ping"} }, 5000);
			keep = ping["offline"].toBool () == safemode;
		}
		catch (ChimeraError&) {
			keep = false;
		}
		if (keep) {
			return;
		}
		socket.write ("{\"cmd\": \"shutdown\"}\n");
		socket.waitForBytesWritten (500);
		socket.abort ();
		QElapsedTimer t;
		t.start ();
		while (t.elapsed () < 5000 && tryConnect (200)) {
			socket.abort ();
			QThread::msleep (200);
		}
		socket.abort ();
	}
	if (process && process->state () != QProcess::NotRunning) {
		process->kill ();
		process->waitForFinished (3000);
	}
	process = std::make_unique<QProcess> ();
	process->setWorkingDirectory (QString::fromStdString (bridgeDir));
	auto env = QProcessEnvironment::systemEnvironment ();
	env.insert ("PYTHONUTF8", "1");
	process->setProcessEnvironment (env);
	process->setProcessChannelMode (QProcess::MergedChannels);
	process->setStandardOutputFile (QString::fromStdString (logPath ()), QIODevice::Append);
	QStringList args{ "run", "chimera-qm-bridge", "--port", QString::number (port),
					  "--parent-pid", QString::number (QCoreApplication::applicationPid ()) };
	if (safemode) {
		args << "--offline";
	}
	process->start (QString::fromStdString (uvExe), args);
	if (!process->waitForStarted (10000)) {
		thrower ("Could not launch the QM bridge (" + uvExe + " run chimera-qm-bridge in " + bridgeDir + "): "
				 + process->errorString ().toStdString ());
	}
	QElapsedTimer timer;
	timer.start ();
	while (timer.elapsed () < timeoutMs) {
		if (process->state () == QProcess::NotRunning) {
			thrower ("The QM bridge exited during startup (exit code " + std::to_string (process->exitCode ())
					 + "). Last lines of " + logPath () + ":\n" + logTail ());
		}
		if (tryConnect (250)) {
			return;
		}
		QCoreApplication::processEvents (QEventLoop::ExcludeUserInputEvents, 50);
		QThread::msleep (250);
	}
	thrower ("The QM bridge did not answer on port " + std::to_string (port) + " within "
			 + std::to_string (timeoutMs / 1000) + " s. Last lines of " + logPath () + ":\n" + logTail ());
}

void QmBridgeClient::stop () {
	if (isConnected () && process) {
		socket.write ("{\"cmd\": \"shutdown\"}\n");
		socket.waitForBytesWritten (500);
	}
	socket.abort ();
	if (process) {
		if (process->state () != QProcess::NotRunning) {
			process->kill ();
			process->waitForFinished (3000);
		}
		process.reset ();
	}
}

QJsonObject QmBridgeClient::request (const QJsonObject& req, int timeoutMs) {
	if (!tryConnect (1000)) {
		// bridge died or was never started: (re)launch it
		start ();
	}
	QJsonObject msg = req;
	unsigned id = nextId++;
	msg["id"] = static_cast<int>(id);
	QByteArray line = QJsonDocument (msg).toJson (QJsonDocument::Compact);
	line.append ('\n');
	if (socket.write (line) != line.size () || !socket.waitForBytesWritten (5000)) {
		socket.abort ();
		thrower ("Failed to send '" + req["cmd"].toString ().toStdString () + "' to the QM bridge: "
				 + socket.errorString ().toStdString ());
	}
	QElapsedTimer timer;
	timer.start ();
	while (true) {
		int nl = rxBuffer.indexOf ('\n');
		if (nl >= 0) {
			QByteArray reply = rxBuffer.left (nl);
			rxBuffer.remove (0, nl + 1);
			QJsonParseError perr;
			QJsonDocument doc = QJsonDocument::fromJson (reply, &perr);
			if (perr.error != QJsonParseError::NoError || !doc.isObject ()) {
				thrower ("QM bridge sent an unreadable reply: " + reply.left (200).toStdString ());
			}
			QJsonObject obj = doc.object ();
			if (obj.contains ("id") && static_cast<unsigned>(obj["id"].toInt ()) != id) {
				continue;  // stale reply to an earlier, timed-out request
			}
			if (!obj["ok"].toBool ()) {
				thrower ("QM: " + obj["error"].toString ().toStdString ());
			}
			return obj;
		}
		int left = timeoutMs - static_cast<int>(timer.elapsed ());
		if (left <= 0) {
			thrower ("QM bridge did not reply to '" + req["cmd"].toString ().toStdString () + "' within "
					 + std::to_string (timeoutMs / 1000) + " s");
		}
		if (!socket.waitForReadyRead (std::min (left, 200))) {
			if (socket.state () != QAbstractSocket::ConnectedState) {
				thrower ("Lost the connection to the QM bridge. Last lines of " + logPath () + ":\n" + logTail ());
			}
			continue;
		}
		rxBuffer.append (socket.readAll ());
	}
}
