// 데모용 샘플 코드.
#include "InventoryComponent.h"

UInventoryComponent::UInventoryComponent()
{
	PrimaryComponentTick.bCanEverTick = false;
	Items.SetNum(MaxSlots);
}

const FInventoryItem& UInventoryComponent::GetItem(int32 Index) const
{
	return Items[Index];
}

bool UInventoryComponent::AddItem(FName ItemId, int32 Count)
{
	for (FInventoryItem& Item : Items)
	{
		if (Item.ItemId.IsNone())
		{
			Item.ItemId = ItemId;
			Item.Count = Count;
			return true;
		}
	}
	return false;
}
