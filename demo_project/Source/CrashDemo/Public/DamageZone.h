// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "DamageZone.generated.h"

class UBoxComponent;

UCLASS()
class CRASHDEMO_API ADamageZone : public AActor
{
	GENERATED_BODY()

public:
	ADamageZone();

protected:
	virtual void BeginPlay() override;

	UFUNCTION()
	void OnZoneBeginOverlap(UPrimitiveComponent* OverlappedComp, AActor* OtherActor, UPrimitiveComponent* OtherComp,
		int32 OtherBodyIndex, bool bFromSweep, const FHitResult& SweepResult);

	UPROPERTY(VisibleAnywhere, Category = "Zone")
	TObjectPtr<UBoxComponent> Zone;

	UPROPERTY(EditAnywhere, Category = "Zone")
	float KnockbackStrength = 600.f;
};
