import type {Folder, FolderList} from './agentConsoleApi';

/** The steps above the open folder. The home folder starts the path when it is inside it. */
export function folderSteps({home, parents}: Pick<FolderList, 'home' | 'parents'>): Folder[] {
  const start = parents.findIndex(item => item.path === home);
  return start < 0 ? parents : [{name: 'Home', path: home}, ...parents.slice(start + 1)];
}

/** The folder that holds this one, to start among its neighbours. */
export function folderAbove(folder: string): string {
  const path = folder.replace(/[\\/]+$/, ''), end = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return end > 0 ? path.slice(0, end) : folder.slice(0, 1) || folder;
}

/** The other projects that Nexus knows, at most four, without the one that is chosen. */
export function recentFolders(recent: string[], chosen: string): string[] {
  return [...new Set(recent)].filter(item => item && item !== chosen).slice(0, 4);
}

export function matchingFolders(folders: Folder[], text: string): Folder[] {
  const wanted = text.trim().toLowerCase();
  return wanted ? folders.filter(item => item.name.toLowerCase().includes(wanted)) : folders;
}
