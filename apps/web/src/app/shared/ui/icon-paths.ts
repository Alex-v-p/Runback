/** The one stroke set of the design, on a 24 grid. Path data only; `app-icon` draws it. */
export const ICON_PATHS = {
  alert: 'M12 4 2.5 20h19zM12 10v4.5M12 17.5h.01',
  bookmark: 'M6 4h12v16l-6-4.5L6 20z',
  camera: 'M4 8h4l1.5-2.5h5L16 8h4v11H4zM12 10.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6z',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  clock: 'M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 8v4.5l3 1.5',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  down: 'M5 9l7 7 7-7',
  download: 'M12 4v11M7.5 11l4.5 4.5 4.5-4.5M4 20h16',
  edit: 'M4 20l1-4L16 5l3 3L8 19z',
  eye: 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z',
  'eye-off':
    'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM4 4l16 16',
  file: 'M6 3h8l4 4v14H6zM14 3v4h4',
  filter: 'M4 6h16M7 12h10M10 18h4',
  flag: 'M6 21V4h11l-2 4 2 4H6',
  folder: 'M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  games:
    'M7 8h10a4 4 0 0 1 4 4.5l-.6 4a2.4 2.4 0 0 1-4.3 1L14.5 15h-5l-1.6 2.5a2.4 2.4 0 0 1-4.3-1l-.6-4A4 4 0 0 1 7 8zM8 10.5v3M6.5 12h3M16 11h.01M17.5 13h.01',
  grid: 'M4 4h6.5v6.5H4zM13.5 4H20v6.5h-6.5zM4 13.5h6.5V20H4zM13.5 13.5H20V20h-6.5z',
  history: 'M4 12a8 8 0 1 0 2.5-5.8L4 8.5M4 4v4.5h4.5M12 8v4.5l3 1.5',
  home: 'M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z',
  hourglass: 'M7 4h10M7 20h10M8 4v3.5l4 4.5 4-4.5V4M8 20v-3.5l4-4.5 4 4.5V20',
  image: 'M4 5h16v14H4zM8.5 8.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM4 17l5-4 3 2.5 3.5-3.5L20 16',
  info: 'M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 11v5M12 8h.01',
  layers: 'M12 4 3 9l9 5 9-5zM3 14l9 5 9-5',
  left: 'M15 5l-7 7 7 7',
  'left-out': 'M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM8.5 12h7',
  link: 'M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.7-5.7L12 7M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.7 5.7L12 17',
  list: 'M4 6h16M4 12h16M4 18h16',
  key: 'M8 12a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM10.8 13.2 19 5M16 8l2.5 2.5M13.5 10.5l2 2',
  lock: 'M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3',
  missing:
    'M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9.5 10.5l5 5M14.5 10.5l-5 5',
  monitor: 'M3 4h18v12H3zM12 16v4M8 20h8',
  more: 'M5 11.5v1M12 11.5v1M19 11.5v1',
  moved:
    'M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM8 13h7M12.5 10.5 15 13l-2.5 2.5',
  offline:
    'M3 3l18 18M8.5 15.5a5 5 0 0 1 7 0M5.5 12a9.5 9.5 0 0 1 4-2.3M13.5 9.3A9.5 9.5 0 0 1 18.5 12M12 19h.01',
  pause: 'M8 5v14M16 5v14',
  pdf: 'M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6',
  person: 'M12 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM5 20a7 6 0 0 1 14 0',
  phone: 'M7 3h10v18H7zM11 18h2',
  power: 'M12 4v8M7 6.5a7.5 7.5 0 1 0 10 0',
  question:
    'M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM9.8 9.8a2.3 2.3 0 1 1 3.4 2c-.8.5-1.2.9-1.2 1.7M12 16h.01',
  refresh:
    'M20 12a8 8 0 0 1-14 5.3L4 15.5M4 12a8 8 0 0 1 14-5.3L20 8.5M20 4v4.5h-4.5M4 20v-4.5h4.5',
  right: 'M9 5l7 7-7 7',
  search: 'M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM16 16l4.5 4.5',
  settings:
    'M4 7h9M17 7h3M4 17h3M11 17h9M15 5a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM9 15a2 2 0 1 1 0 4 2 2 0 0 1 0-4z',
  sort: 'M8 5v14M4.5 15.5 8 19l3.5-3.5M16 19V5M12.5 8.5 16 5l3.5 3.5',
  'to-end': 'M4 12h11M11.5 8 15.5 12l-4 4M19.5 5v14',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5',
  undo: 'M8 5 4 9l4 4M4 9h10a5.5 5.5 0 0 1 0 11h-3',
  up: 'M5 15l7-7 7 7',
  video: 'M4 6h11v12H4zM15 10.5l5-3v9l-5-3z',
  x: 'M6 6l12 12M18 6 6 18',
} as const;

/** Play and the sign of Runback are filled, so `app-icon` draws them itself. */
export type IconName = keyof typeof ICON_PATHS | 'play' | 'runback';
