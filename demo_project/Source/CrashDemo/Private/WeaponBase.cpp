// 데모용 샘플 코드.
#include "WeaponBase.h"
#include "Engine/World.h"
#include "CollisionQueryParams.h"

void UWeaponBase::OnEquipped(AActor* NewOwner)
{
	OwnerActor = NewOwner;
	ShotsFired = 0;
}

void UWeaponBase::Fire(const FVector& Origin, const FVector& Direction)
{
	++ShotsFired;

	UWorld* World = OwnerActor->GetWorld();
	FHitResult Hit;
	FCollisionQueryParams Params(SCENE_QUERY_STAT(WeaponFire), false, OwnerActor);
	if (World->LineTraceSingleByChannel(Hit, Origin, Origin + Direction * Range, ECC_Visibility, Params))
	{
		UE_LOG(LogTemp, Log, TEXT("Hit %s for %.1f"), *GetNameSafe(Hit.GetActor()), Damage);
	}
}
