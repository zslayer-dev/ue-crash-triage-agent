// 데모용 샘플 코드.
#pragma once

#include "CoreMinimal.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "QuestManager.generated.h"

DECLARE_MULTICAST_DELEGATE_TwoParams(FOnQuestProgress, FName /*QuestId*/, int32 /*Progress*/);

UCLASS()
class CRASHDEMO_API UQuestManager : public UGameInstanceSubsystem
{
	GENERATED_BODY()

public:
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;

	void SetObjectiveProgress(FName QuestId, int32 Progress);
	void LinkQuests(FName From, FName To) { LinkedQuests.Add(From, To); }

	FOnQuestProgress OnQuestProgress;

private:
	void HandleQuestProgress(FName QuestId, int32 Progress);

	TMap<FName, int32> ProgressByQuest;
	TMap<FName, FName> LinkedQuests;
};
