// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "ScoreLibrary.generated.h"

class APlayerState;

UCLASS()
class CRASHDEMO_API UScoreLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	static void AddKillScore(APlayerState* Scorer, int32 Points);
};
