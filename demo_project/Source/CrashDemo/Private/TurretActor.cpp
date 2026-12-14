// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "TurretActor.h"
#include "HealthComponent.h"
#include "LootDropComponent.h"
#include "ScoreLibrary.h"
#include "Engine/World.h"
#include "TimerManager.h"
#include "GameFramework/Controller.h"

ATurretActor::ATurretActor()
{
	PrimaryActorTick.bCanEverTick = false;
	Health = CreateDefaultSubobject<UHealthComponent>(TEXT("Health"));
	LootDrop = CreateDefaultSubobject<ULootDropComponent>(TEXT("LootDrop"));

	// 생성 시각을 기록해 두었다가 생존 시간 통계에 쓴다.
	SpawnTime = GetWorld()->GetTimeSeconds();
}

void ATurretActor::BeginPlay()
{
	Super::BeginPlay();
	Ammo = MaxAmmo;
}

void ATurretActor::Shoot()
{
	if (--Ammo <= 0)
	{
		StartReload();
	}
}

void ATurretActor::StartReload()
{
	GetWorldTimerManager().SetTimer(ReloadTimer, FTimerDelegate::CreateLambda([this]()
	{
		Ammo = MaxAmmo;
		UE_LOG(LogTemp, Log, TEXT("%s reloaded"), *GetName());
	}), ReloadTime, false);
}

void ATurretActor::HandleDeath(AController* Killer)
{
	UScoreLibrary::AddKillScore(Killer->PlayerState, KillScore);
	LootDrop->DropLoot();
	Destroy();
}
