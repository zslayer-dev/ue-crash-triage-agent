// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "LootDropComponent.h"
#include "Engine/World.h"

void ULootDropComponent::DropLoot()
{
	if (!LootClass)
	{
		return;
	}

	// 다른 물체와 겹치는 위치에는 전리품을 만들지 않는다.
	FActorSpawnParameters Params;
	Params.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::DontSpawnIfColliding;

	const FVector Location = GetOwner()->GetActorLocation();
	AActor* Loot = GetWorld()->SpawnActor<AActor>(LootClass, Location, FRotator::ZeroRotator, Params);
	Loot->SetLifeSpan(LootLifeSpan);
}
