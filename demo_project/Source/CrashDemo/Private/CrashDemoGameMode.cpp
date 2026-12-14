// 데모용 샘플 코드.
#include "CrashDemoGameMode.h"

void ACrashDemoGameMode::RegisterPlayer(APlayerController* PC)
{
	RegisteredPlayers.AddUnique(PC);
}
