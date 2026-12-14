// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "HealthComponent.generated.h"

UCLASS(ClassGroup = (Custom), meta = (BlueprintSpawnableComponent))
class CRASHDEMO_API UHealthComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	void ApplyDamage(float Amount);
	float GetHealth() const { return Health; }

	UPROPERTY(EditDefaultsOnly, Category = "Health")
	float MaxHealth = 100.f;

protected:
	virtual void BeginPlay() override;

private:
	UPROPERTY(VisibleInstanceOnly, Category = "Health")
	float Health = 0.f;
};
