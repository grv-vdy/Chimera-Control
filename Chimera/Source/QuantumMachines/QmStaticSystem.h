#pragma once
// Static (manual) control of every QM channel - the QM counterpart of the TTL / DAC panels, laid out like
// customer-jila-ak 00_output_control's CW bank GUI: one card per channel with a live readout, Enter-to-apply
// (or Apply), a quick-zero button, plus Zero All. Edits are applied live by the bridge's hold program.
#include "QmStructures.h"
#include <GeneralObjects/IChimeraSystem.h>
#include <functional>
#include <map>
#include <string>
#include <vector>

class QmCore;
class QLabel;
class QLineEdit;
class QPushButton;
class QGridLayout;
class QVBoxLayout;
class QTimer;

class QmStaticSystem : public IChimeraSystem {
	public:
		QmStaticSystem (IChimeraQtWindow* parent, QmCore& core);
		void initialize ();
		// Connects to (or launches) the bridge, then builds one card per channel. Safe to call again.
		void connectBridge ();
		// Values from a .Config. Applied at once if the bridge is up, otherwise as soon as it is.
		void setValues (const std::map<std::string, QmStaticValue>& values);
		std::map<std::string, QmStaticValue> getValues () const { return current; }
		std::string statusString () const;
		// called after the channel list changed (connect, rename), e.g. to update script highlighting
		std::function<void ()> onHardwareChanged;

	private:
		struct Card {
			QmChannelInfo info;
			QLabel* readout = nullptr;
			QLineEdit* freq = nullptr;  // rf: MHz
			QLineEdit* level = nullptr;  // rf: amplitude V; dc: volts at the device
			QPushButton* toggle = nullptr;  // digital
		};
		void buildCards ();
		QWidget* makeCard (Card& card);
		void applyCard (Card& card);
		void quickZero (Card& card);
		void renameChannel (std::string oldName);
		void send (const std::map<std::string, QmStaticValue>& values);
		void refresh ();
		void showCard (Card& card);
		void reportError (const std::string& msg);
		// green "Connected" / orange / red indicator next to the title
		void showConnection (const std::string& state);

		QmCore& core;
		std::vector<Card> cards;
		std::map<std::string, QmStaticValue> current;  // last values confirmed by the bridge
		std::map<std::string, QmStaticValue> pendingConfig;  // from a config opened before the bridge was up
		bool havePendingConfig = false;
		std::string lastApplied;
		QLabel* statusLabel = nullptr;
		QLabel* connLabel = nullptr;
		QLabel* errorLabel = nullptr;
		QLabel* warnLabel = nullptr;
		QPushButton* connectButton = nullptr;
		QPushButton* zeroAllButton = nullptr;
		QVBoxLayout* cardArea = nullptr;
		QWidget* cardHolder = nullptr;
		QTimer* timer = nullptr;
};
