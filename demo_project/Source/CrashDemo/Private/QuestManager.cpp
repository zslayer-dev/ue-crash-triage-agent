// 데모용 샘플 코드. 크래시 진단 평가를 위해 버그를 일부러 심어 두었다.
#include "QuestManager.h"

void UQuestManager::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);

	// 진행도가 바뀌면 연계된 퀘스트도 같은 진행도로 맞춘다.
	OnQuestProgress.AddUObject(this, &UQuestManager::HandleQuestProgress);
}

void UQuestManager::SetObjectiveProgress(FName QuestId, int32 Progress)
{
	ProgressByQuest.Add(QuestId, Progress);
	OnQuestProgress.Broadcast(QuestId, Progress);
}

void UQuestManager::HandleQuestProgress(FName QuestId, int32 Progress)
{
	if (const FName* Linked = LinkedQuests.Find(QuestId))
	{
		SetObjectiveProgress(*Linked, Progress);
	}
}
