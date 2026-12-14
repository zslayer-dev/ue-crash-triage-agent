// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Character.h"
#include "CrashDemoCharacter.generated.h"

class UWeaponBase;
class UInventoryComponent;

UCLASS()
class CRASHDEMO_API ACrashDemoCharacter : public ACharacter
{
	GENERATED_BODY()

public:
	ACrashDemoCharacter();

	virtual void BeginPlay() override;
	virtual void SetupPlayerInputComponent(UInputComponent* PlayerInputComponent) override;

	void EquipWeapon(TSubclassOf<UWeaponBase> WeaponClass);
	void Fire();
	void UseQuickSlot(int32 SlotNumber);

	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "Inventory")
	TObjectPtr<UInventoryComponent> Inventory;

	UPROPERTY(EditDefaultsOnly, Category = "Weapon")
	TSubclassOf<UWeaponBase> DefaultWeaponClass;

private:
	// 현재 장착 무기. 런타임에 NewObject로 생성한다.
	UWeaponBase* CurrentWeapon = nullptr;

	float LastFireTime = 0.f;
};
