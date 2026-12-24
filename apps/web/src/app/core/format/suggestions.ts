/** The reason beside a suggested game, in the same words on every page (rule 391). */
export type SuggestionReason =
  | { kind: 'own-folder'; folder: string }
  | { kind: 'folder-above'; folder: string }
  | { kind: 'playthrough-folder'; folder: string; gameFolder: string }
  | { kind: 'name-contains'; word: string }
  | { kind: 'name-only-clue'; word: string; files: number }
  | { kind: 'two-titles'; first: string; second: string }
  | { kind: 'new-game'; folder: string }
  | { kind: 'other-version'; of: string; game: string };

export function formatSuggestionReason(reason: SuggestionReason): string {
  switch (reason.kind) {
    case 'own-folder':
      return `The folder is named ${reason.folder}.`;
    case 'folder-above':
      return `The folder above it is named ${reason.folder}.`;
    case 'playthrough-folder':
      return `In the folder ${reason.folder}, inside ${reason.gameFolder}.`;
    case 'name-contains':
      return `Its name contains “${reason.word}”. It isn’t in a game folder.`;
    case 'name-only-clue':
      return reason.files === 1
        ? `Its name is the only clue: “${reason.word}”.`
        : `Their names are the only clue: “${reason.word}”.`;
    case 'two-titles':
      return `Its name contains “${reason.first}” and “${reason.second}”. It isn’t in a game folder.`;
    case 'new-game':
      return `New game, from the folder name ${reason.folder}.`;
    case 'other-version':
      return `${reason.of} is another version of it, and that is ${reason.game}.`;
  }
}
