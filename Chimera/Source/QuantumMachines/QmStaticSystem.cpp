#include "stdafx.h"
#include "QmStaticSystem.h"
#include "QmCore.h"
#include <GeneralUtilityFunctions/Thrower.h>
#include <PrimaryWindows/IChimeraQtWindow.h>
#include <QDoubleValidator>
#include <QFrame>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QInputDialog>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QTimer>
#include <QVBoxLayout>

namespace {
	const int CARD_COLUMNS = 4;
	const char* DIRTY_STYLE = "QLineEdit { border: 1px solid #e0a030; }";

	QString num (double v, int digits) {
		return QString::number (v, 'g', digits);
	}

	QString portName (const QmChannelInfo& c) {
		return QString ("FEM%1 %2%3").arg (c.fem).arg (c.isDigital () ? "DO" : "AO").arg (c.port);
	}
}

QmStaticSystem::QmStaticSystem (IChimeraQtWindow* parent, QmCore& core_)
	: IChimeraSystem (parent), core (core_) {}

void QmStaticSystem::initialize () {
	auto* layout = new QVBoxLayout (this);
	layout->setContentsMargins (4, 4, 4, 4);

	auto* header = new QHBoxLayout ();
	auto* title = new QLabel ("QM OPX1000 - static outputs", this);
	title->setStyleSheet ("font-weight: bold;");
	statusLabel = new QLabel ("bridge not started", this);
	statusLabel->setStyleSheet ("font-family: Consolas, monospace;");
	connLabel = new QLabel (this);
	header->addWidget (title);
	header->addWidget (connLabel);
	header->addStretch (1);
	header->addWidget (statusLabel);
	layout->addLayout (header);
	showConnection ("disconnected");

	auto* buttons = new QHBoxLayout ();
	connectButton = new QPushButton ("Connect bridge", this);
	connectButton->setToolTip ("Connect to the chimera_qm bridge, starting it if it is not running");
	connect (connectButton, &QPushButton::released, [this]() { connectBridge (); });
	zeroAllButton = new QPushButton ("Zero All", this);
	zeroAllButton->setToolTip ("All RF amplitudes, DC levels and digital outputs to 0 (frequencies are kept)");
	connect (zeroAllButton, &QPushButton::released, [this]() {
		try {
			lastApplied = core.zero ();
			errorLabel->clear ();
		}
		catch (ChimeraError& err) {
			reportError (err.trace ());
		}
		refresh ();
	});
	zeroAllButton->setEnabled (false);
	auto* hint = new QLabel ("Edit a value and press Enter (or Apply). RF: amplitude 0 = off.", this);
	buttons->addWidget (connectButton);
	buttons->addWidget (zeroAllButton);
	buttons->addWidget (hint);
	buttons->addStretch (1);
	layout->addLayout (buttons);

	errorLabel = new QLabel (this);
	errorLabel->setStyleSheet ("color: #ff6060;");
	errorLabel->setWordWrap (true);
	warnLabel = new QLabel (this);
	warnLabel->setStyleSheet ("color: #e0a030;");
	warnLabel->setWordWrap (true);
	layout->addWidget (errorLabel);
	layout->addWidget (warnLabel);
	if (core.offline ()) {
		warnLabel->setText ("QM_SAFEMODE: the bridge runs offline - values are checked and kept, "
							"but nothing is sent to the OPX.");
	}

	auto* scroll = new QScrollArea (this);
	scroll->setWidgetResizable (true);
	cardHolder = new QWidget ();
	cardArea = new QVBoxLayout (cardHolder);
	cardArea->setContentsMargins (0, 0, 0, 0);
	scroll->setWidget (cardHolder);
	layout->addWidget (scroll, 1);

	timer = new QTimer (this);
	connect (timer, &QTimer::timeout, [this]() { refresh (); });
}

void QmStaticSystem::showConnection (const std::string& state) {
	QString text, color;
	if (state == "disconnected") {
		text = QString (QChar (0x25CF)) + " Not connected";
		color = "#ff5050";
	}
	else if (core.offline ()) {
		text = QString (QChar (0x25CF)) + " Bridge connected - OFFLINE (QM_SAFEMODE)";
		color = "#e0a030";
	}
	else if (state == "error") {
		text = QString (QChar (0x25CF)) + " Bridge connected - OPX error";
		color = "#e0a030";
	}
	else {
		text = QString (QChar (0x25CF)) + QString::fromStdString (" Connected to OPX " + core.opxHost ());
		color = "#30d050";
	}
	connLabel->setText (text);
	connLabel->setStyleSheet ("font-weight: bold; color: " + color + ";");
}

void QmStaticSystem::reportError (const std::string& msg) {
	errorLabel->setText (QString::fromStdString (msg));
	emit error (QString::fromStdString ("QM static: " + msg + "\r\n"), 1);
}

void QmStaticSystem::connectBridge () {
	timer->stop ();
	statusLabel->setText ("starting bridge (the first start on a PC can take a minute)...");
	connectButton->setEnabled (false);
	statusLabel->repaint ();
	try {
		core.connect ();
		core.hardware ();
		current = core.getStatic ();
		buildCards ();
		errorLabel->clear ();
		zeroAllButton->setEnabled (true);
		connectButton->setText ("Restart bridge connection");
		if (havePendingConfig) {
			havePendingConfig = false;
			send (pendingConfig);
		}
		timer->start (1000);
	}
	catch (ChimeraError& err) {
		statusLabel->setText ("disconnected");
		showConnection ("disconnected");
		reportError (err.trace ());
	}
	connectButton->setEnabled (true);
	refresh ();
}

void QmStaticSystem::buildCards () {
	cards.clear ();
	while (auto* item = cardArea->takeAt (0)) {
		if (item->widget ()) {
			item->widget ()->deleteLater ();
		}
		delete item;
	}
	for (const auto& c : core.hardware ()) {
		Card card;
		card.info = c;
		cards.push_back (card);
	}
	const std::vector<std::pair<std::string, std::vector<std::string>>> groups = {
		{"RF (amplitude V, frequency MHz)", {"rf", "rf_sticky"}},
		{"DC (volts at the device)", {"dc"}},
		{"Digital", {"digital"}} };
	for (const auto& [label, types] : groups) {
		auto* groupLabel = new QLabel (QString::fromStdString (label), cardHolder);
		groupLabel->setStyleSheet ("font-weight: bold; margin-top: 6px;");
		cardArea->addWidget (groupLabel);
		auto* gridHolder = new QWidget (cardHolder);
		auto* grid = new QGridLayout (gridHolder);
		grid->setContentsMargins (0, 0, 0, 0);
		grid->setSpacing (6);
		int k = 0;
		for (auto& card : cards) {
			if (std::find (types.begin (), types.end (), card.info.type) == types.end ()) {
				continue;
			}
			grid->addWidget (makeCard (card), k / CARD_COLUMNS, k % CARD_COLUMNS);
			k++;
		}
		for (int col = 0; col < CARD_COLUMNS; col++) {
			grid->setColumnStretch (col, 1);
		}
		cardArea->addWidget (gridHolder);
	}
	cardArea->addStretch (1);
	for (auto& card : cards) {
		showCard (card);
	}
}

QWidget* QmStaticSystem::makeCard (Card& card) {
	const auto& c = card.info;
	auto* frame = new QFrame (cardHolder);
	frame->setFrameShape (QFrame::StyledPanel);
	auto* v = new QVBoxLayout (frame);
	v->setContentsMargins (6, 4, 6, 4);
	v->setSpacing (3);

	auto* top = new QHBoxLayout ();
	auto* name = new QPushButton (QString::fromStdString (c.name), frame);
	name->setFlat (true);
	name->setCursor (Qt::PointingHandCursor);
	name->setToolTip ("Click to rename this channel (saved in QM/qm_hardware.json)");
	name->setStyleSheet ("font-weight: bold; text-align: left; padding: 0px;");
	std::string channelName = c.name;
	connect (name, &QPushButton::released, [this, channelName]() { renameChannel (channelName); });
	auto* port = new QLabel (portName (c) + (c.type == "rf_sticky" ? " (sticky)" : ""), frame);
	card.readout = new QLabel ("--", frame);
	card.readout->setStyleSheet ("font-family: Consolas, monospace;");
	top->addWidget (name);
	top->addWidget (port);
	top->addStretch (1);
	top->addWidget (card.readout);
	v->addLayout (top);

	auto* row = new QHBoxLayout ();
	auto makeEdit = [&](QString label, double lo, double hi, int decimals) {
		auto* lab = new QLabel (label, frame);
		auto* edit = new QLineEdit (frame);
		auto* val = new QDoubleValidator (lo, hi, decimals, edit);
		val->setNotation (QDoubleValidator::StandardNotation);
		edit->setValidator (val);
		edit->setToolTip (QString ("%1 .. %2").arg (lo).arg (hi));
		connect (edit, &QLineEdit::textEdited, [edit]() { edit->setStyleSheet (DIRTY_STYLE); });
		connect (edit, &QLineEdit::returnPressed, [this, &card]() { applyCard (card); });
		row->addWidget (lab);
		row->addWidget (edit, 1);
		return edit;
	};
	if (c.isRf ()) {
		card.freq = makeEdit ("MHz", 0, 400, 6);
		card.level = makeEdit ("V", c.minV, c.maxV, 5);
	}
	else if (c.isDc ()) {
		card.level = makeEdit ("V", c.minV, c.maxV, 5);
	}
	if (c.isDigital ()) {
		card.toggle = new QPushButton ("OFF", frame);
		card.toggle->setCheckable (true);
		connect (card.toggle, &QPushButton::clicked, [this, &card]() { applyCard (card); });
		row->addWidget (card.toggle, 1);
	}
	else {
		auto* apply = new QPushButton ("Apply", frame);
		connect (apply, &QPushButton::released, [this, &card]() { applyCard (card); });
		auto* zero = new QPushButton (c.isRf () ? "0 V (off)" : "0 V", frame);
		connect (zero, &QPushButton::released, [this, &card]() { quickZero (card); });
		row->addWidget (apply);
		row->addWidget (zero);
	}
	v->addLayout (row);
	return frame;
}

void QmStaticSystem::showCard (Card& card) {
	const auto& c = card.info;
	auto it = current.find (c.name);
	if (it == current.end ()) {
		return;
	}
	const auto& s = it->second;
	if (c.isRf ()) {
		card.readout->setText (QString ("%1 MHz | %2 V%3").arg (s.freqMhz, 0, 'f', 3).arg (s.ampV, 0, 'f', 4)
							   .arg (s.ampV == 0 ? " (off)" : ""));
		if (card.freq->styleSheet ().isEmpty ()) {
			card.freq->setText (num (s.freqMhz, 10));
		}
		if (card.level->styleSheet ().isEmpty ()) {
			card.level->setText (num (s.ampV, 6));
		}
	}
	else if (c.isDc ()) {
		card.readout->setText (QString ("%1 V").arg (s.valueV, 0, 'f', 4));
		if (card.level->styleSheet ().isEmpty ()) {
			card.level->setText (num (s.valueV, 6));
		}
	}
	else {
		card.readout->setText (s.on ? "ON" : "off");
		card.toggle->setChecked (s.on);
		card.toggle->setText (s.on ? "ON" : "OFF");
	}
}

void QmStaticSystem::applyCard (Card& card) {
	const auto& c = card.info;
	QmStaticValue v = current.count (c.name) ? current[c.name] : QmStaticValue{};
	bool ok = true;
	if (c.isRf ()) {
		double f = card.freq->text ().toDouble (&ok);
		if (!ok) {
			reportError (c.name + ": frequency \"" + card.freq->text ().toStdString () + "\" is not a number");
			return;
		}
		double a = card.level->text ().toDouble (&ok);
		if (!ok) {
			reportError (c.name + ": amplitude \"" + card.level->text ().toStdString () + "\" is not a number");
			return;
		}
		v.freqMhz = f;
		v.ampV = a;
	}
	else if (c.isDc ()) {
		double x = card.level->text ().toDouble (&ok);
		if (!ok) {
			reportError (c.name + ": voltage \"" + card.level->text ().toStdString () + "\" is not a number");
			return;
		}
		v.valueV = x;
	}
	else {
		v.on = card.toggle->isChecked ();
	}
	send ({ {c.name, v} });
}

void QmStaticSystem::renameChannel (std::string oldName) {
	bool ok = false;
	QString text = QInputDialog::getText (this, "Rename QM channel",
		QString::fromStdString ("New name for \"" + oldName + "\" (a-z, 0-9, _).\n"
								"QM scripts that use the old name have to be edited."),
		QLineEdit::Normal, QString::fromStdString (oldName), &ok);
	std::string newName = text.trimmed ().toLower ().toStdString ();
	if (!ok || newName.empty () || newName == oldName) {
		return;
	}
	try {
		core.renameChannel (oldName, newName);
		if (current.count (oldName)) {
			current[newName] = current[oldName];
			current.erase (oldName);
		}
		errorLabel->clear ();
		buildCards ();
		if (onHardwareChanged) {
			onHardwareChanged ();
		}
		emit notification (QString::fromStdString ("QM channel renamed: " + oldName + " -> " + newName + "\r\n"), 0);
	}
	catch (ChimeraError& err) {
		reportError (err.trace ());
	}
	refresh ();
}

void QmStaticSystem::quickZero (Card& card) {
	QmStaticValue v = current.count (card.info.name) ? current[card.info.name] : QmStaticValue{};
	v.ampV = 0;
	v.valueV = 0;
	send ({ {card.info.name, v} });
}

void QmStaticSystem::send (const std::map<std::string, QmStaticValue>& values) {
	try {
		lastApplied = core.setStatic (values);
		errorLabel->clear ();
		for (auto& card : cards) {
			if (values.count (card.info.name)) {
				if (card.freq) card.freq->setStyleSheet ("");
				if (card.level) card.level->setStyleSheet ("");
			}
		}
	}
	catch (ChimeraError& err) {
		reportError (err.trace ());
	}
	refresh ();
}

void QmStaticSystem::setValues (const std::map<std::string, QmStaticValue>& values) {
	std::map<std::string, QmStaticValue> known;
	std::string unknown;
	bool haveHardware = core.isConnected () && !cards.empty ();
	for (const auto& [name, v] : values) {
		if (haveHardware && std::none_of (cards.begin (), cards.end (),
										  [&](const Card& c) { return c.info.name == name; })) {
			unknown += " " + name;
			continue;
		}
		known[name] = v;
	}
	if (!unknown.empty ()) {
		emit warning (QString::fromStdString ("QM config: channels not in qm_hardware.json, ignored:" + unknown + "\r\n"), 1);
	}
	if (!haveHardware) {
		pendingConfig = known;
		havePendingConfig = true;
		return;
	}
	for (auto& card : cards) {
		if (card.freq) card.freq->setStyleSheet ("");
		if (card.level) card.level->setStyleSheet ("");
	}
	send (known);
}

void QmStaticSystem::refresh () {
	if (!core.isConnected ()) {
		statusLabel->setText ("disconnected");
		showConnection ("disconnected");
		zeroAllButton->setEnabled (false);
		return;
	}
	try {
		QmStatus st = core.status ();
		current = core.getStatic ();
		QString text = QString::fromStdString (st.state);
		if (st.state == "running") {
			text += QString (" | run %1: %2 / %3 shots").arg (st.runId)
				.arg (st.shotsDone < 0 ? QString ("?") : QString::number (st.shotsDone)).arg (st.shotsTotal);
		}
		if (core.offline ()) {
			text += " | OFFLINE";
		}
		if (!lastApplied.empty ()) {
			text += QString::fromStdString (" | last edit: " + lastApplied);
		}
		statusLabel->setText (text);
		showConnection (st.state);
		zeroAllButton->setEnabled (true);
		if (st.state == "running") {
			warnLabel->setText ("A QM run is going: static edits are applied when it finishes.");
		}
		else if (st.state == "error") {
			warnLabel->setText (QString::fromStdString (st.message));
		}
		else if (!core.offline ()) {
			warnLabel->clear ();
		}
		for (auto& card : cards) {
			showCard (card);
		}
	}
	catch (ChimeraError& err) {
		statusLabel->setText ("disconnected");
		showConnection ("disconnected");
		errorLabel->setText (QString::fromStdString (err.trace ()));
	}
}

std::string QmStaticSystem::statusString () const {
	std::string s = "QM OPX1000 bridge: ";
	if (!core.isConnected ()) {
		return s + "not connected\n";
	}
	return s + (core.offline () ? "connected, OFFLINE (QM_SAFEMODE)" : "connected") + ", "
		+ std::to_string (cards.size ()) + " channels\n";
}
