const EDITABLE_WORK_ITEM_TYPES = new Set(['requirement', 'task', 'bug'])

export function resolveWorkbenchWorkflowCommand(item, commandType) {
  const objectId = Number(item?.id)
  if (!['edit', 'view_history'].includes(commandType) || !EDITABLE_WORK_ITEM_TYPES.has(item?.object_type) || !Number.isInteger(objectId) || objectId <= 0) {
    return null
  }
  return {
    kind: commandType,
    objectType: item.object_type,
    objectId
  }
}
