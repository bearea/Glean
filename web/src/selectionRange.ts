export function allSelectedInRange(selected: ReadonlySet<string>, ids: readonly string[]) {
  return ids.length > 0 && ids.every((id) => selected.has(id));
}
export function toggleSelectionRange(selected: ReadonlySet<string>, ids: readonly string[]) {
  const next = new Set(selected),
    clear = allSelectedInRange(selected, ids);
  for (const id of ids) {
    if (clear) next.delete(id);
    else next.add(id);
  }
  return next;
}
