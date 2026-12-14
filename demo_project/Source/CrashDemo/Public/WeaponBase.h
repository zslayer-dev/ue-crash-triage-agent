// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "WeaponBase.generated.h"

UCLASS(Blueprintable)
class CRASHDEMO_API UWeaponBase : public UObject
{
	GENERATED_BODY()

public:
	void OnEquipped(AActor* NewOwner);
	void Fire(const FVector& Origin, const FVector& Direction);

	UPROPERTY(EditDefaultsOnly, Category = "Weapon")
	float Damage = 10.f;

	UPROPERTY(EditDefaultsOnly, Category = "Weapon")
	float Range = 5000.f;

private:
	UPROPERTY()
	TObjectPtr<AActor> OwnerActor;

	int32 ShotsFired = 0;
};
