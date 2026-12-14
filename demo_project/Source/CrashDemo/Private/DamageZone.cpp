// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "DamageZone.h"
#include "Components/BoxComponent.h"
#include "CrashDemoCharacter.h"

ADamageZone::ADamageZone()
{
	Zone = CreateDefaultSubobject<UBoxComponent>(TEXT("Zone"));
	RootComponent = Zone;
}

void ADamageZone::BeginPlay()
{
	Super::BeginPlay();
	Zone->OnComponentBeginOverlap.AddDynamic(this, &ADamageZone::OnZoneBeginOverlap);
}

void ADamageZone::OnZoneBeginOverlap(UPrimitiveComponent* OverlappedComp, AActor* OtherActor, UPrimitiveComponent* OtherComp,
	int32 OtherBodyIndex, bool bFromSweep, const FHitResult& SweepResult)
{
	// 함정 구역에 들어온 캐릭터를 바깥으로 밀어낸다.
	ACrashDemoCharacter* Character = Cast<ACrashDemoCharacter>(OtherActor);
	const FVector Push = (Character->GetActorLocation() - GetActorLocation()).GetSafeNormal() * KnockbackStrength;
	Character->LaunchCharacter(Push, true, false);
}
