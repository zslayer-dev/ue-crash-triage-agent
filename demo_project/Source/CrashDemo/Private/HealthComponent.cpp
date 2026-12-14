// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "HealthComponent.h"

void UHealthComponent::BeginPlay()
{
	Super::BeginPlay();
	Health = MaxHealth;
}

void UHealthComponent::ApplyDamage(float Amount)
{
	Health -= Amount;

	// 체력은 항상 양수여야 한다.
	check(Health > 0.f);

	UE_LOG(LogTemp, Log, TEXT("%s took %.1f damage (HP %.1f)"), *GetNameSafe(GetOwner()), Amount, Health);
}
