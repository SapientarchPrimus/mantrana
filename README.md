# Mantrana

Claude, Gemini and your local Ollama models in one desktop app.

## Set up

1. Close Mantrana if it's open, then double-click `setup.cmd`. It installs everything into this folder, runs the tests and adds Mantrana to your desktop and Start menu. Run it again after any update.
2. If you haven't yet, open a terminal in this folder and run `.\mantrana signin` to sign in with your Claude plan.
3. Start Ollama, then open Mantrana from its desktop icon.
4. To add or change your Gemini key, open Settings at the top right of the window. Create the key in [Google AI Studio](https://aistudio.google.com/), in a project with **no billing account**.

## Use it

- Click Claude, Gemini or Local under the text box to choose who answers. The name beside each one changes its model for this chat.
- The answer on the large sheet is the one your next question follows. "Continue from this" switches to another, and "Read all of it" opens a long one.
- Add photos and files with the paperclip, by pasting, or by dropping them on the window: pictures, PDF, Word, PowerPoint, Excel, text and code, up to 10 per question and 25 MB each. If your local model can't see pictures, one that can answers instead.
- **Work it out together** appears when at least two have answered. They check each other's answers, each looking for what it's good at, and one of them writes a combined answer. Claude and Gemini take turns at that; the menu beside the button lets you pick one instead. That uses one more call for each of them.
- **Local only**, set before the first message, blocks Claude and Gemini for that chat permanently.
- Rename or delete a chat from the three dots beside its name. Light, dark and Follow Windows are at the top right.
- Enter sends. Shift+Enter starts a new line.

## Good to know

- Claude answers count against your normal plan limits. Mantrana uses a Claude API key only if you switch to API billing yourself.
- On a free Gemini key, Google may use what you send. Keep private material in Local only chats.
- Chats are saved in `council.db` in the `.council` folder in your user folder, unencrypted. The Claude program may also keep its own session logs in your `.claude` folder.
- If Mantrana won't open, look at `council.log` in the `.council` folder.

## Commands

| Command | What it does |
| --- | --- |
| `.\mantrana` | Opens the app |
| `.\mantrana ask "..."` | Asks all three models in the terminal |
| `.\mantrana models` | Lists the models each account offers |
| `.\mantrana usage` | Shows recorded calls and tokens |
| `.\mantrana key claude`, then `.\mantrana use --claude-billing api` | Pays for Claude by API key instead of your plan; `--claude-billing plan` switches back |

The interface source is in `ui`. It's already built, so you need Node.js only to change it: run `npm install` and `npm run build` there.

The folder, the `council` package and the `.council` data folder keep the app's first name so saved chats and keys carry over.
