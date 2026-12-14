// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "TurretActor.generated.h"

class UHealthComponent;
class ULootDropComponent;

UCLASS()
class CRASHDEMO_API ATurretActor : public AActor
{
	GENERATED_BODY()

public:
	ATurretActor();

	void Shoot();
	void HandleDeath(AController* Killer);

protected:
	virtual void BeginPlay() override;
	void StartReload();

	UPROPERTY(VisibleAnywhere, Category = "Turret")
	TObjectPtr<UHealthComponent> Health;

	UPROPERTY(VisibleAnywhere, Category = "Turret")
	TObjectPtr<ULootDropComponent> LootDrop;

	UPROPERTY(EditDefaultsOnly, Category = "Turret")
	int32 MaxAmmo = 30;

	UPROPERTY(EditDefaultsOnly, Category = "Turret")
	float ReloadTime = 2.f;

	UPROPERTY(EditDefaultsOnly, Category = "Turret")
	int32 KillScore = 100;

private:
	int32 Ammo = 0;
	float SpawnTime = 0.f;
	FTimerHandle ReloadTimer;
};
