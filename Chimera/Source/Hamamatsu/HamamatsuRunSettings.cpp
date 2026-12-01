// created by Mark O. Brown
#include "stdafx.h"
#include "HamamatsuRunSettings.h"

unsigned __int64 HamamatsuRunSettings::totalPicsInVariation ( ) const{
	return repetitionsPerVariation * picsPerRepetition;
}

unsigned long long HamamatsuRunSettings::totalPicsInExperiment ( ) const{
	return  totalPicsInVariation() * totalVariations;
}

