export interface AskDisplayRow {
  row: [string, string];
  cumulative: number;
}

export function askRowsForDisplay(asks: [string, string][]): AskDisplayRow[] {
  let cumulative = 0;
  return asks.slice(0, 10)
    .map((row) => ({ row, cumulative: cumulative += Number(row[1]) }))
    .reverse();
}
