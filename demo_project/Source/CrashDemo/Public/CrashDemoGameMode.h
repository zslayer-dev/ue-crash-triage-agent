// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "CrashDemoGameMode.generated.h"

UCLASS()
class CRASHDEMO_API ACrashDemoGameMode : public AGameModeBase
{
	GENERATED_BODY()

public:
	void RegisterPlayer(APlayerController* PC);

private:
	UPROPERTY()
	TArray<TObjectPtr<APlayerController>> RegisteredPlayers;
};
