import Meta from 'gi://Meta';

import {pickHerdrWindow, windowOwners} from './herdr.ts';

/** The terminal window that hosts one of these herdr clients, given as process ancestries. */
export function findHerdrWindow(ancestries: readonly (readonly number[])[]): Meta.Window | null {
    const windows = global.display.get_tab_list(Meta.TabList.NORMAL_ALL, null);
    const owners = windowOwners(ancestries, new Set(windows.map(w => w.get_pid())));
    return pickHerdrWindow(
        windows.filter(w => owners.has(w.get_pid())),
        w => w.get_title() as string | null,
    );
}
