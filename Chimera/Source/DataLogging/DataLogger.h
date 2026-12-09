// created by Mark O. Brown
#pragma once
#include "nidaqmx2.h"
#include <ExperimentThread/ExpRuntimeData.h>
#include "RealTimeDataAnalysis/DataAnalysisControl.h"					  

#include <GeneralObjects/Matrix.h>
#include <GeneralImaging/imageParameters.h>
#include <DigitalOutput/DoCore.h>
#include <CMOSCamera/CMOSSetting.h>
#include <ExperimentMonitoringAndStatus/InfluxTypes.h>
// there's potentially a typedef conflict with a python file which also typedefs ssize_t.
#define ssize_t h5_ssize_t
#include "H5Cpp.h"
#undef ssize_t
#include <vector>
#include <string>
#include <functional>
#include <mutex>

class AoSystem;
struct ExperimentThreadInput;
/*
 * Handles the writing of h5 files. Some parts of this are effectively HDF5 wrappers.
 */
class DataLogger : public IChimeraSystem {
	public:
		DataLogger(std::string systemLocation, IChimeraQtWindow* parent);
		~DataLogger( );
		void logMasterRuntime ( const ExpRuntimeData& expRuntime);
		void logError ( H5::Exception& err );
		void initializeDataFiles( std::string specialName="", bool needsCal=true);
		

		void writeMakoPic(std::vector<double> image, int width, int height, CameraInfo::name name);
		void writeHamamatsuPic(const Matrix<uint16_t>& image, const imageParameters& dims);
		void writeTemperature(std::pair<std::vector<long long>, std::vector<double>> timedata, std::string identifier );
		void writePressure(std::pair<std::vector<long long>, std::vector<double>> timedata, std::string identifier, InfluxDataUnitType::mode unit);
		void writeVolts ( unsigned currentVoltNumber, std::vector<float64> data );
		void assertCalibrationFilesExist ();
		void logMasterInput( ExperimentThreadInput* input );
		void logMiscellaneousStart();
		void logParameters( const std::vector<parameterType>& variables, H5::Group& group );
		void logFunctions( H5::Group& group );
		void logAoSystemSettings ( AoSystem& aoSys);
		void logDoSystemSettings ( DoCore& doSys );
		void logPlotData ( std::string name );
		int getCalibrationFileIndex ();
		static void getDataLocation ( std::string base, std::string& todayFolder, std::string& fullPath );
		void normalCloseFile();
		bool isFileOpen() const { return fileIsOpen; }
		void deleteFile(std::string fileName = "");
		int getDataFileNumber( );
		void assertClosed ();
		std::string getFullError (H5::Exception& err);
		void initOptimizationFile ( );
		void updateOptimizationFile ( std::string appendTxt );
		void finOptimizationFile ( );
		unsigned getNextFileNumber ( );
		std::string getMostRecentDateString ( );
		// the core file.
		H5::H5File file;
		// Guards `file` / `fileIsOpen`: Hamamatsu frames are written from the camera grabber thread while other
		// threads write to and close the same file. Every DataLogger entry point that touches the file locks it.
		// Recursive because some entry points call others.
		std::recursive_mutex fileMutex;
		// a bunch of overloaded wrapper functions for making the main "log" functions above much cleaner.
		H5::DataSet writeDataSet (bool data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (unsigned data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (unsigned __int64 data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (int data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (double data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::vector<double> data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::vector<float> data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::vector<long long> data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::vector<unsigned __int64> data, std::string name, H5::Group& group);
		// 16-bit camera pixels, written straight from the caller's buffer (no copy / widening).
		H5::DataSet writeDataSet (const uint16_t* data, size_t count, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::string data, std::string name, H5::Group& group);
		H5::DataSet writeDataSet (std::vector<std::string> dataVec, std::string name, H5::Group& group);
		void writeAttribute (double data, std::string name, H5::DataSet& dset);
		void writeAttribute (bool data, std::string name, H5::DataSet& dset);
		H5::DataSet voltsDataSet;
		std::map<CameraInfo::name, H5::DataSet> MakoPictureDataset;
		// for the entire set
		std::map<CameraInfo::name, H5::DataSpace> MakoPicureSetDataSpace;
		// just one pic
		std::map<CameraInfo::name, H5::DataSpace> MakoPicDataSpace;

		H5::DataSpace voltsDataSpace, voltsSetDataSpace;
		std::map<CameraInfo::name, unsigned> currentMakoPicNumber;
		unsigned currentHamamatsuPicNumber = 0;
		std::string mr_dayStr, mr_monthStr, mr_yearStr;

	private:
		std::ofstream optFile;
	    bool fileIsOpen;
		std::string mostRecentInitializationDate;
		std::string dataFilesBaseLocation;
		std::string todayFolder;
		int currentDataFileNumber;
		std::string mostRecentDateString;
};


template <class type> void writeDataSet( type data, H5::Group group ){
	H5::DataSet rightSet = imageDims.createDataSet( "Right", H5::PredType::NATIVE_INT, H5::DataSpace( 1, rank1 ) );
	rightSet.write( &settings.imageSettings.right, H5::PredType::NATIVE_INT );
}

