// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "LootDropComponent.generated.h"

UCLASS(ClassGroup = (Custom), meta = (BlueprintSpawnableComponent))
class CRASHDEMO_API ULootDropComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	void DropLoot();

	UPROPERTY(EditDefaultsOnly, Category = "Loot")
	TSubclassOf<AActor> LootClass;

	UPROPERTY(EditDefaultsOnly, Category = "Loot")
	float LootLifeSpan = 30.f;
};
