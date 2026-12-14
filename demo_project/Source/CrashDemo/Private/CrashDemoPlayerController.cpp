// 데모용 샘플 코드.
#include "CrashDemoPlayerController.h"
#include "CrashDemoGameMode.h"

void ACrashDemoPlayerController::BeginPlay()
{
	Super::BeginPlay();

	// 플레이어를 게임 모드에 등록해 점수판에 표시한다.
	ACrashDemoGameMode* GameMode = Cast<ACrashDemoGameMode>(GetWorld()->GetAuthGameMode());
	GameMode->RegisterPlayer(this);
}
