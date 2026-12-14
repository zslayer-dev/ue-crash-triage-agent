// 데모용 샘플 코드.
#include "ScoreLibrary.h"
#include "GameFramework/PlayerState.h"

void UScoreLibrary::AddKillScore(APlayerState* Scorer, int32 Points)
{
	Scorer->SetScore(Scorer->GetScore() + Points);
}
