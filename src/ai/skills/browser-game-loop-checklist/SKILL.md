---
name: browser-game-loop-checklist
description: Checklist for writing and reviewing single-file canvas games with a fixed-timestep loop (snake, tetris, pong) before declaring them done
when_to_use: writing or reviewing a small canvas/browser game before calling it done
examples: make a snake game | review my tetris game loop
tools: delegate, code_task
---
# Browser game loop checklist

1. **Clamp frame delta.** `requestAnimationFrame` pauses in background tabs. Use `acc += Math.min(t - lastTime, 250)` so returning to the tab does not run dozens of steps at once.
2. **Ignore modified keys.** Return early from keydown when Ctrl, Meta or Alt is held, so browser shortcuts still work. Only call `preventDefault` on keys the game handles.
3. **Input queue.** Queue at most 2 direction inputs. Check reversal against the last queued direction, not the current one.
4. **Spawn from free cells.** Build the list of free cells, then pick one. Handle an empty list (win state).
5. **Restart resets everything.** Reset state, timers, the accumulator and the HUD. Keep only intentional persistence such as the best score.
6. **Verify inside the workspace.** Extract the inline script to a file in the workspace and run `node --check`. If checks are blocked by permissions, report the result as UNVERIFIED and never as passed.