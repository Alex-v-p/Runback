/** What Hide from library reaches (rule 387). */

// ASSUMPTION(BE5b): the present call has no safe Undo, so nothing calls it yet: every Hide and
// Show in library again is greyed. Step 12 connects them.

export interface FileOfRecording {
  entryId: string;
}

/**
 * A row in Folders hides only that file. Everywhere else it is the whole recording with all its
 * files, as one action with one Undo.
 */
export function hideReach(
  place: 'folderRow' | 'elsewhere',
  chosen: FileOfRecording,
  allFiles: FileOfRecording[],
): string[] {
  const files = place === 'folderRow' ? [chosen] : allFiles;

  return files.map((file) => file.entryId);
}
