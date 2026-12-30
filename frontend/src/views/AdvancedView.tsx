import {PageContainer} from '../components/PageContainer';
import {getAdvancedEntries, type ViewId} from '../navigationRegistry';

export function AdvancedView({memoryEnabled, onNavigate}: {
  memoryEnabled: boolean; onNavigate: (id: ViewId) => void;
}) {
  return <PageContainer testId="advanced-view" width="readable" className="space-y-5">
    <header>
      <h1 className="text-xl font-semibold">Advanced</h1>
      <p className="mt-1 text-sm text-surface-500">You do not need these pages for the daily work with your agents.</p>
    </header>
    <ul className="grid gap-3 sm:grid-cols-2">
      {getAdvancedEntries({memoryEnabled}).map(entry => <li key={entry.id}>
        <button type="button" className="h-full w-full rounded-lg border border-surface-200 p-4 text-left hover:bg-surface-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 dark:border-surface-700 dark:hover:bg-surface-800" onClick={() => onNavigate(entry.id)}>
          <span className="block text-sm font-medium">{entry.label}</span>
          <span className="mt-1 block text-sm text-surface-500">{entry.description}</span>
        </button>
      </li>)}
    </ul>
  </PageContainer>;
}
