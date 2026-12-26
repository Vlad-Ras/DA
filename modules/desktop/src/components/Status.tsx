export default function Status({ value }: { value: string }) {
  const normalized = value.toLowerCase();
  const tone = normalized.includes('готов') || normalized.includes('заверш') ? 'success' : normalized.includes('соглас') || normalized.includes('ожида') ? 'warning' : normalized.includes('архив') || normalized.includes('приостанов') ? 'neutral' : 'info';
  return <span className={`status status--${tone}`}><i/>{value}</span>;
}
