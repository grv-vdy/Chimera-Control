// ///Archive ZZP

// #include "stdafx.h"
// #include "StaticDDSFlume.h"

// StaticDDSFlume::StaticDDSFlume(std::string portAddress, unsigned baudrate, bool safemode)
// 	: boostFlume(safemode, portAddress, baudrate)
// 	, SAFEMODE(safemode)
// 	, readComplete(true)
// {
// 	boostFlume.setReadCallback(boost::bind(&StaticDDSFlume::readCallback, this, _1));
// 	boostFlume.setErrorCallback(boost::bind(&StaticDDSFlume::errorCallback, this, _1));
// }

// std::string StaticDDSFlume::query(std::string msg)
// {
//     return std::string();
// }

// void StaticDDSFlume::write(std::string msg)
// {
// 	readRegister.clear();
// 	errorMsg.clear();
// 	readComplete = false;
// 	/*write data to serial port*/
// 	std::vector<unsigned char> byteMsg(msg.cbegin(), msg.cend());
// 	boostFlume.write(byteMsg);
// 	/*check exception after write*/
// 	if (auto e = boostFlume.lastException()) {
// 		try {
// 			boost::rethrow_exception(e);
// 		}
// 		catch (boost::system::system_error& e) {
// 			throwNested("Error seen in writing to serial port " + str(boostFlume.portID) + ". Error: " + e.what());
// 		}
// 	}
// }

// // This should be called with a expectation of reading something, e.g. after writing and that is why the reading register etc is not initialized. 
// // Otherwise it will throw
// std::string StaticDDSFlume::read()
// {
// 	if (SAFEMODE) {
// 		return std::string("static DDS is in safemode.");
// 	}
// 	std::string recv;
// 	/*read register after write*/
// 	for (auto idx : range(200)) {
// 		if (readComplete) {
// 			recv = std::string(readRegister.cbegin(), readRegister.cend());
// 			break;
// 		}
// 		Sleep(1);
// 	}
// 	/*check reading error and reading result and if reading is complete*/
// 	if (recv.empty() || !readComplete) {
// 		thrower("Reading is empty and timed out for 200ms in reading from windfreak serial port " + str(boostFlume.portID) + ".");
// 	}
// 	if (!errorMsg.empty()) {
// 		thrower("Nothing feeded back from static DDS, something might be wrong with it." + recv + "\r\nError message: " + errorMsg);
// 	}
// 	recv.erase(std::remove(recv.begin(), recv.end(), '\n'), recv.end());
// 	return recv;
// }

// void StaticDDSFlume::resetConnection()
// {
// 	boostFlume.disconnect();
// 	Sleep(10);
// 	boostFlume.reconnect();
// }

// void StaticDDSFlume::readCallback(int byte)
// {
// 	if (byte < 0 || byte >255) {
// 		thrower("Byte value readed needs to be in range 0-255.");
// 	}
// 	readRegister.push_back(byte);
// 	if (byte == '\n') {
// 		readComplete = true;
// 	}
// }

// void StaticDDSFlume::errorCallback(std::string error)
// {
// 	errorMsg = error;
// }

///



#include "stdafx.h"
#include "StaticDDSFlume.h"

#include "stdafx.h"
#include "StaticDDSFlume.h"

StaticDDSFlume::StaticDDSFlume(std::string portAddress, unsigned baudrate, bool safemode)
    : boostFlume(safemode, portAddress, baudrate)
    , SAFEMODE(safemode)
    , readComplete(true)
{
    boostFlume.setReadCallback(boost::bind(&StaticDDSFlume::readCallback, this, _1));
    boostFlume.setErrorCallback(boost::bind(&StaticDDSFlume::errorCallback, this, _1));
}
void StaticDDSFlume::write(std::string msg)
{
    readRegister.clear();
    errorMsg.clear();
    readComplete = false;

    // Ensure command ends with newline
    // if (!msg.empty() && msg.back() != '\n') {
    //     msg += '\n';
    // }
    std::vector<unsigned char> byteMsg(msg.begin(), msg.end());
    boostFlume.write(byteMsg);

    if (auto e = boostFlume.lastException()) {
        try {
            boost::rethrow_exception(e);
        } catch (boost::system::system_error& e) {
            throwNested("Error writing to serial port " + str(boostFlume.portID) + ": " + e.what());
        }
    }
}

std::string StaticDDSFlume::read()
{
    if (SAFEMODE) {
        return "static DDS is in safemode.";
    }

    std::string recv;
    for (auto idx : range(200)) {
        if (readComplete) {
            recv = std::string(readRegister.cbegin(), readRegister.cend());
            break;
        }
        Sleep(1);
    }

    if (recv.empty() && !readRegister.empty()) {
        recv = std::string(readRegister.cbegin(), readRegister.cend());
    }

    if (recv.empty()) {
        std::string msg = "Reading timed out or empty after 200ms from port " + str(boostFlume.portID);
        if (!errorMsg.empty()) {
            msg += ". Serial error: " + errorMsg;
        }
        thrower(msg);
    }

    if (!errorMsg.empty()) {
        thrower("Device returned error: " + errorMsg + "\nResponse: " + recv);
    }

    // Strip trailing line terminators
    recv.erase(std::remove(recv.begin(), recv.end(), '\n'), recv.end());
    recv.erase(std::remove(recv.begin(), recv.end(), '\r'), recv.end());
    return recv;
}

void StaticDDSFlume::resetConnection()
{
    if (SAFEMODE) return;
    try {
        boostFlume.disconnect();
    }
    catch (ChimeraError&) {
        // port may already be closed (e.g. a previous reconnect failed), just try to open it again
    }
    Sleep(100);
    boostFlume.reconnect();
    Sleep(50);
}

void StaticDDSFlume::readCallback(int byte)
{
    if (byte < 0 || byte > 255) {
        thrower("Invalid byte read: must be in range 0–255.");
    }
    readRegister.push_back(static_cast<char>(byte));
    if (byte == '\n' || byte == '\r') {
        readComplete = true;
    }
}

void StaticDDSFlume::errorCallback(std::string error)
{
    errorMsg = error;
}

// --- Valon 5009B Specific Commands ---

void StaticDDSFlume::setFrequency(double frequencyMHz, int ch)
{
    // Command: Source ch; Frequency frequencyMHzM
    std::string cmd = "Source " + std::to_string(ch+1) + "; F " + std::to_string(frequencyMHz) + "\r";
    write(cmd);
}

void StaticDDSFlume::setOutputLevel(double plevel, int ch)
{
    // Command: Source <1|2>; ATT <0|31.5>
    std::string plevelStr;

   
    // Compute attenuation from 15 dBm
    double diff = 15.0 - plevel;

    // Round to nearest 0.25
    double att = std::round(diff / 0.25) * 0.25;

    plevelStr = std::to_string(att);


    std::string cmd = "Source " + std::to_string(ch + 1) + "; ATT " + plevelStr + "\r";
    write(cmd);
}

void StaticDDSFlume::setCwMode(int ch)
{
    if (SAFEMODE) return;
    std::string cmd = "Source " + std::to_string(ch + 1) + "; MODe CW\r";
    write(cmd);
}

void StaticDDSFlume::setReferenceFrequency(double refMHz)
{
    std::string cmd = "REF " + std::to_string(refMHz);
    write(cmd);
}

// Start a native Valon sweep on the specified source (ch is 0-based)
void StaticDDSFlume::startSweep(double startMHz, double stopMHz, double stepMHz, unsigned rateMs, int ch)
{
    if (SAFEMODE) return;
    int src = ch + 1; // Valon expects 1/2
    // Set mode to sweep for the source
    write("Source " + std::to_string(src) + "; MODe SWEep\r");

    // STARt <F> in units -- use M for MHz
    write("Source " + std::to_string(src) + "; STARt " + std::to_string(startMHz) + "M\r");

    // STOP <F>
    write("Source " + std::to_string(src) + "; STOP " + std::to_string(stopMHz) + "M\r");

    // STEP <F>
    write("Source " + std::to_string(src) + "; STEP " + std::to_string(stepMHz) + "M\r");

    // RATE <ms>
    write("Source " + std::to_string(src) + "; RATE " + std::to_string(rateMs) + "\r");

    // Start the sweep for the source - RUN with source index
    // Per manual: RUN 1 starts source1, RUN 2 source2, RUN 3 both
    write("RUN " + std::to_string(src) + "\r");
}

void StaticDDSFlume::stopSweep(int ch)
{
    if (SAFEMODE) return;
    int src = ch + 1;
    // Halt command: use HALT <n> (per manual conventions)
    write("HALT " + std::to_string(src) + "\r");
}

// Send ID? and wait for a complete "Valon Technology, <model>, <serial>, <version>" line.
// Returns false if no complete reply arrived within timeoutMs.
bool StaticDDSFlume::tryReadSerial(std::string& serial, unsigned timeoutMs)
{
    write("ID?\r");
    for (unsigned elapsed = 0; elapsed < timeoutMs; elapsed += 10) {
        Sleep(10);
        std::string buf(readRegister.cbegin(), readRegister.cend());
        auto start = buf.find("Valon");
        if (start == std::string::npos) {
            continue;
        }
        auto end = buf.find_first_of("\r\n", start);
        if (end == std::string::npos) {
            continue; // line not finished yet
        }
        auto line = buf.substr(start, end - start);
        size_t first = line.find(',');
        size_t second = (first == std::string::npos) ? std::string::npos : line.find(',', first + 1);
        if (second == std::string::npos) {
            return false; // garbled reply
        }
        size_t third = line.find(',', second + 1);
        serial = line.substr(second + 1, (third == std::string::npos) ? std::string::npos : third - second - 1);
        serial.erase(0, serial.find_first_not_of(" \t"));
        serial.erase(serial.find_last_not_of(" \t") + 1);
        return !serial.empty();
    }
    return false;
}

std::string StaticDDSFlume::getSerialNumberOnly()
{
    if (SAFEMODE) {
        return "safemode(" + boostFlume.portID + ")";
    }
    const int maxAttempts = 5;
    for (int attempt = 0; attempt < maxAttempts; ++attempt) {
        try {
            if (attempt >= 2) {
                // plain retries did not help, reopen the serial port before asking again
                resetConnection();
            }
            std::string serial;
            if (tryReadSerial(serial, 500)) {
                return serial;
            }
        }
        catch (...) {
            // Non-fatal: not all devices reliably answer ID? at startup.
        }
        Sleep(100);
    }
    return "Unknown(" + boostFlume.portID + ")";
}