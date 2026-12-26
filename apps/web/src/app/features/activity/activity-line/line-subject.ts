/** The one thing a line is about, where its page and its history can be opened. */

import { Address, addresses } from '../../../core/addresses/addresses';
import type { ActivityLineData } from '../../../shared/activity-line/activity-words';

export interface LineSubject {
  name: string;
  address: Address;
  /** As in `history=` (rule 89); null for what has no panel of its own. */
  history: string | null;
}

interface Named {
  id: string;
  name: string;
  key?: string;
  path?: string;
  year?: number | null;
}

const VIDEO_NAME = /\.(mp4|mkv|mov|avi|webm|m4v|ts|flv|wmv)$/i;

const PICTURE_NAME = /\.(png|jpe?g|webp|gif|bmp|avif|pdf)$/i;

/** A thing that was taken away can't be opened any more. */
const GONE_ACTION = /\.(removed|deleted|ungrouped)$/;

/** Undone, such a line made nothing that is still there. */
const MADE_ACTION = /\.(added|saved|created)$/;

export function namedIn(line: ActivityLineData, subject: string): Named | null {
  const found = line.context?.[subject] as Named | undefined;

  return found?.id ? found : null;
}

/** Where a file or recording of the line opens: a video in the player. */
export function fileAddress(line: ActivityLineData): { name: string; address: Address } | null {
  const file = namedIn(line, 'file');
  const recording = namedIn(line, 'recording');
  const isPicture = !!file && PICTURE_NAME.test(file.name);

  if (recording && !isPicture) {
    return { name: recording.name, address: addresses.watch(recording.id) };
  }

  return file ? { name: file.name, address: addresses.view(file.id) } : null;
}

/** Whether the sentence names the one file of the line, whatever else was saved with it. */
export function namesItsFile(line: ActivityLineData & { title: string }): boolean {
  // "Added 3 bookmarks in Session 10.mp4" names the file, and is about the 3.
  if (line.action.startsWith('bookmarks.')) {
    return false;
  }

  return ['file', 'recording'].some((subject) => {
    const name = namedIn(line, subject)?.name;

    return !!name && line.title.includes(name);
  });
}

export function lineSubject(line: ActivityLineData): LineSubject | null {
  const isTakenBack = !!line.undone_by && MADE_ACTION.test(line.action);

  const isAboutMany = line.part_count > 1 && !namesItsFile(line);

  if (isAboutMany || GONE_ACTION.test(line.action) || isTakenBack) {
    return null;
  }

  const game = namedIn(line, 'game');
  const playthrough = namedIn(line, 'playthrough');
  const source = namedIn(line, 'source');
  const year = namedIn(line, 'year');

  switch (line.target_type) {
    case 'game':
      return game && subject(game.name, addresses.game(game.id), `game:${game.id}`);

    case 'playthrough':
      return (
        game &&
        playthrough &&
        subject(
          playthrough.name,
          addresses.playthrough(game.id, playthrough.id),
          `playthrough:${playthrough.id}`,
        )
      );

    case 'saved_search':
      return line.target_id && line.target_label
        ? subject(
            line.target_label,
            addresses.search({ saved: line.target_id }),
            `search:${line.target_id}`,
          )
        : null;

    case 'source':
      return source?.key ? subject(source.name, addresses.sources(source.key), null) : null;

    case 'dataset':
      return source?.key && year
        ? subject(year.name, addresses.sources(source.key, year.year ?? 'other'), null)
        : null;

    default: {
      const file = fileAddress(line);
      const entry = namedIn(line, 'file');
      const folder = namedIn(line, 'folder');

      if (file) {
        return subject(file.name, file.address, entry ? `file:${entry.id}` : null);
      }

      // A note of a playthrough, and a line about a folder.
      if (game && playthrough) {
        return subject(
          playthrough.name,
          addresses.playthrough(game.id, playthrough.id),
          `playthrough:${playthrough.id}`,
        );
      }

      return folder?.path && source?.key
        ? subject(
            folder.name,
            addresses.folder(source.key, folder.path),
            `folder:${source.key}/${folder.path}`,
          )
        : null;
    }
  }
}

/** The id of the file whose small picture can be asked for: only pictures and PDFs have one. */
export function pictureFileId(line: ActivityLineData): string | null {
  const file = namedIn(line, 'file');

  return file && pictureOfName(file.name) ? file.id : null;
}

export function pictureOfName(name: string): boolean {
  return PICTURE_NAME.test(name) && !VIDEO_NAME.test(name);
}

function subject(name: string, address: Address, history: string | null): LineSubject {
  return { name, address, history };
}
