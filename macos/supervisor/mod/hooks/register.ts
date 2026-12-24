import type { Register } from 'claude-code'

// There are mods that name every session after what it is about, with /rename. The office and the other sessions
// find this one by its name.
export const register: Register = on => {
  on('command.run', { command: 'rename' }, () => ({ text: 'This session stays SUPERVISOR.' }))
}
