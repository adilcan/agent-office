// Agent Office pin: Wayland clients can't ask to stay on top, so this tiny extension does
// it for one window (app id io.github.adilcan.AgentOffice): when it first maps -> always on top
// + on every workspace. Size/position/tiling stay the user's (window menu toggles "Always
// on Top" off again).
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_ID = 'io.github.adilcan.AgentOffice';

export default class AgentOfficePin extends Extension {
    enable() {
        this._createdId = global.display.connect('window-created', (_d, win) => this._pin(win, false));
        for (const actor of global.get_window_actors())
            this._pin(actor.meta_window, true);
    }

    disable() {
        global.display.disconnect(this._createdId);
        for (const actor of global.get_window_actors()) {
            const win = actor.meta_window;
            if (this._ours(win) && win.is_above())
                win.unmake_above();
        }
    }

    _ours(win) {
        return win && (win.get_gtk_application_id() === APP_ID || win.get_wm_class() === APP_ID);
    }

    _pin(win, existing) {
        if (!this._ours(win))
            return;
        const pin = () => {
            win.make_above();
            win.stick();
        };
        if (existing) {
            pin();
            return;
        }
        const actor = win.get_compositor_private();
        const id = actor.connect('first-frame', () => {
            actor.disconnect(id);
            pin();
        });
    }
}
