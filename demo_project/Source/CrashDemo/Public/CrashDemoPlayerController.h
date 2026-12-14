// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/PlayerController.h"
#include "CrashDemoPlayerController.generated.h"

UCLASS()
class CRASHDEMO_API ACrashDemoPlayerController : public APlayerController
{
	GENERATED_BODY()

protected:
	virtual void BeginPlay() override;
};
