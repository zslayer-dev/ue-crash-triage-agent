// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "CrashDemoCharacter.h"
#include "InventoryComponent.h"
#include "WeaponBase.h"

ACrashDemoCharacter::ACrashDemoCharacter()
{
	PrimaryActorTick.bCanEverTick = false;
	Inventory = CreateDefaultSubobject<UInventoryComponent>(TEXT("Inventory"));
}

void ACrashDemoCharacter::BeginPlay()
{
	Super::BeginPlay();

	if (DefaultWeaponClass)
	{
		EquipWeapon(DefaultWeaponClass);
	}
}

void ACrashDemoCharacter::SetupPlayerInputComponent(UInputComponent* PlayerInputComponent)
{
	Super::SetupPlayerInputComponent(PlayerInputComponent);
	// 입력 바인딩은 데모에서 생략 (Enhanced Input 에셋 필요)
}

void ACrashDemoCharacter::EquipWeapon(TSubclassOf<UWeaponBase> WeaponClass)
{
	CurrentWeapon = NewObject<UWeaponBase>(this, WeaponClass);
	CurrentWeapon->OnEquipped(this);
}

void ACrashDemoCharacter::Fire()
{
	const float Now = GetWorld()->GetTimeSeconds();
	if (Now - LastFireTime < 0.1f)
	{
		return;
	}
	LastFireTime = Now;

	if (CurrentWeapon)
	{
		CurrentWeapon->Fire(GetActorLocation(), GetActorForwardVector());
	}
}

void ACrashDemoCharacter::UseQuickSlot(int32 SlotNumber)
{
	// 퀵슬롯 UI는 1번부터 번호를 매긴다.
	const FInventoryItem& Item = Inventory->GetItem(SlotNumber);
	UE_LOG(LogTemp, Log, TEXT("Use item %s"), *Item.ItemId.ToString());
}
