# Changelog

**English** | [简体中文](CHANGELOG.zh-CN.md)

What changed in each SnipDo Translate release. The app shows this list on the **About** page in Settings.

## 13.7.1 — 2026-12-30

- **Download updates in the background.** The update window used to stay on screen until the download finished. Click **Download in background** to hide it: a ring around the icon on the **Settings** button shows the progress instead. So do the tray icon's tooltip and the **About** page, where you can bring the window back or cancel the download.
- **Restart when it suits you.** After a download in the background, the app doesn't restart by itself. A notification says the update is ready, the icon on the **Settings** button turns into a teal install icon, and **Restart now** on the **About** page installs it. If you keep the update window open, the app still restarts by itself.

## 13.7.0 — 2026-12-30

- **Choose who serves your OpenRouter model.** OpenRouter passes each request on to one of many providers, and their prices, speed and handling of your text differ. The **API** page in Settings now lists the model's providers with their prices and, with an API key, their speed. Tick as many as you like and put them in the order they're tried; a check box decides whether another provider may step in when all of yours are down.
- **Keep your text private.** Tick **Only providers that don't keep your text** to use only providers OpenRouter lists as keeping no data, including any that step in.
- **See what a model can do and costs.** For OpenRouter, the page shows when a model was released, whether it reads images and thinks, and about what 1,000 word lookups cost. Choosing another model sets **Image input** and **Turn off thinking** to match it.
- **DeepSeek V4.1 Flash 1214 to start with.** New installations start on OpenRouter with `deepseek/deepseek-v4.1-flash-1214`, thinking off, served by Morph, then Particle AI, then DeepInfra. In our test it answered faster than GPT-6 Luna at a lower cost, though Luna handled idioms better. A model saved in your settings is kept. If you use OpenRouter with its preset options unchanged, you move to the new model; to go back, enter `openai/gpt-6-luna` on the **API** page.
- **The API page scrolls** when it's taller than the window, so it fits small screens.

## 13.6.1 — 2026-12-22

- **Tables no longer make the text flicker.** While a translation with a table was still arriving, words in its first lines vanished and faded back in. They now stay as they are, in the back-translation too.
- **See on the scroll bar that more is coming.** Once a translation that's still arriving is longer than its box, a teal light runs down the scroll bar and back up, in step with the line under the heading. It fades out when the translation finishes or you stop it. With **Animation effects** off in Windows, the scroll bar's handle turns teal and stays still instead.
- **Tables arrive row by row.** A table used to start as an empty grid whose columns kept moving. Now each row appears once it's complete, borders included.
- **Lines no longer wrap anew when the scroll bar appears.** Its space is kept free from the start, so the text stays where it is as the translation outgrows its box.

## 13.6.0 — 2026-12-22

- **See that a translation is still running.** A thin teal line sweeps to and fro under the translation's heading until the translation is complete, so with a long text you can tell more is coming however far you've scrolled. It fades out when the translation finishes or you stop it. With **Animation effects** off in Windows, it's a still line across the full width.
- **No more flicker while you scroll.** Scrolling a translation that was still arriving made it flicker: the scroll bar disappeared and came back with every update, and a paragraph could flash up as a heading when a list started under it. Both now stay steady, in the back-translation too.
- **Drag the scroll bar while text arrives.** Each update used to make you lose hold of the scroll bar's handle; now it keeps following your drag.
- **Text fades in strictly in reading order.** When text arrived quickly, newer words could show before the ones in front of them.

## 13.5.0 — 2026-12-10

- **Links look like links.** Links in the translation, the back-translation and **History** used to look just like the text around them. They're now blue and underlined everywhere, as in the input box, and hovering one shows where it goes.
- **Ctrl+click opens a link.** Hold Ctrl and the pointer turns into a hand; Ctrl+click opens the link in your browser or mail app. A plain click still places the cursor or selects text, and Ctrl+clicking a link doesn't clear located text. Only web and email links open, so a link to a file or program never runs anything.
- **GPT-6 Luna on OpenRouter.** New installations start on OpenRouter with GPT-6 Luna (`openai/gpt-6-luna`), with image reading on and thinking off. If you use OpenRouter without having set a model of your own, you move from GPT-5.6 Luna to the newer GPT-6 Luna, which costs less than half as much; a model you chose yourself is kept.

## 13.4.0 — 2026-12-08

- **Locate keeps going while you click around.** Clicking in the source, the translation or anywhere else while Locate is finding the matching text no longer cancels it, and neither does scrolling. What you selected stays tinted until the answer arrives, then both sides show as a pair.
- **Cancel when you mean to.** While it locates, the button shows **Locating...** with a spinner and a cross: click it, press Esc or select other text to cancel. Esc also clears located text; in **History** it does that before stepping back to the list.
- **Know when nothing is found.** If nothing matches, or the request fails, the button says **No match found** or **Couldn't locate** for a moment instead of just disappearing.
- **The button stays beside your selection** as the text scrolls.

## 13.3.1 — 2026-11-23

- **Bold beside Chinese punctuation shows as bold.** When a translation marked text bold right next to punctuation, as in `**注意：**请勿关闭` or `这是**“引号”**文字`, the asterisks showed and nothing turned bold. It now shows in bold in the translation, the back-translation, **History** and the input box, and the same goes for Japanese and Korean.
- **Bold lands on the words meant.** One of those marks could pair with the next bold in the line and make the words in between bold instead; each bold now covers just its own words.

## 13.3.0 — 2026-11-18

- **History opens beside the window.** **History** is now a small window of its own next to the main window, so you can keep it open and refer to it while you type; clicking or typing in the main window no longer closes it. It opens on whichever side has room, as tall as the main window, and moves with it.
- **Snap it back.** Moved History somewhere else? Drop it near either side of the main window and it docks there again and moves with it.
- **See what you searched for.** Words you search for are marked in yellow in the list and in an open entry, which scrolls to the first one.
- **Locate in History.** Select text in an open entry's original or translation and click **Locate in translation** or **Locate in original** to highlight the matching text in the other, as in the main window.

## 13.2.0 — 2026-11-12

- **History opens as a panel.** **History** now opens a panel over the window instead of a short menu. It lists every saved entry, not just the last twelve, grouped by day, each with the start of its source and translation, its direction or **Dictionary** and its time, and a search box finds entries by any words in the source or the translation.
- **Look back without stopping a translation.** Clicking an entry shows it in full in the panel, where you can copy its translation. A translation that's running keeps going behind the panel and appears at the top of the list when it finishes. **Open in main window** puts the entry in the panes, and asks first if that would stop a translation.
- **Clear history asks first.** The panel closes with Esc, the **History** button or a click anywhere else in the window, and that click still does what you clicked. The list and entries glide when you scroll them, like the main window's panes.

## 13.1.1 — 2026-11-11

- **Clear stays in its corner.** **Clear** keeps its place at the bottom left whatever you're doing, so it's always where you expect it. When you select text elsewhere, **Edit** appears to its right instead of taking its place.
- **Clear works on a selection too.** Clicking **Clear** on selected text stops its translation and empties both boxes, leaving the input box ready to type in.

## 13.1.0 — 2026-11-11

- **Even text on scaled screens.** On a screen set to 150% or another scale, text keeps the true shapes of its letters, so the strokes of a Chinese character are no longer one pixel thick in some places and two in others. On a 100% screen text stays crisp, also while a scaled screen is connected, and it switches as you move the window between them.
- **The window stays where you put it.** It reopens where you left it, at the size you gave it and maximized if it was, also after a restart, instead of in the middle of the main screen, and a new translation no longer resizes it. If the monitor it was on is unplugged, it opens in the middle of the screen with the mouse pointer.

## 13.0.0 — 2026-11-06

- **Snip and read text.** Press `Ctrl+Alt+O`, click **OCR** or choose **Snip and read text** in the tray to snip part of the screen with Windows' own snip; the text in it is read and translated. The window steps aside while you snip, shows the snip in the input box while it's read and offers **Stop**. The text arrives marked **From image**, with **Show image** and **Copy text**; fix a misread word and press `Ctrl+Enter` to translate again. Change or remove the shortcut on the **Shortcuts** page in Settings.
- Press `Ctrl+V` with a screenshot in the input box, or drop an image file on the window, to read it the same way. **OCR** no longer reads the clipboard on its own, and a failed or stopped read gives back what you had typed.
- The input box shows Markdown as formatting, as MarkText does: headings, lists, quotes, code, emphasis and links, with their marks shown in grey at the caret so you can edit them. MarkText's shortcuts and the right-click **Paragraph** and **Format** menus work too. Pasted web pages and documents keep their structure, and so does the translation.
- The window takes the icon's colours: blue for the source and back-translation, teal for the translation. The source boxes have a faint tint, **Translate** is tinted blue and **Copy** teal, and translations fade in paragraph by paragraph as they arrive.
- A failed translation keeps what arrived and shows the error in a red note with **Try again**; **Stop** leaves a grey **Stopped** note. **Stop** is a small chip beside the translation's heading, so no button moves.
- Smaller touches: rounded check boxes, one style for menus and tooltips, "Mouse back button" instead of "XButton1", short **History** times such as "Today 04:00", a box sized to a looked-up word, and a hint in the empty result naming the shortcut to press.

## 12.7.0 — 2026-11-05

- Scrolling glides smoothly instead of jumping, one frame per refresh of your monitor (for example 100 or 144 times a second). Locating text glides to it too. With **Animation effects** turned off in Windows, everything moves at once as before.
- In the read-only translation, back-translation and changelog, Page Up/Page Down, Space, Home/End and the arrow keys glide as well.
- The **Locate in translation** / **Locate in original** button and the pages in Settings fade in, and the previous translation dims gently when you click **Edit**.
- Scroll bars are slim rounded lines that rest on the text box's own background and widen when you point at them.
- Dropdowns show a simple chevron that turns over while the list is open, and their lists have rounded rows with the **History** menu's purple highlight.
- Scrolling stays smooth in a large or maximized window: the window's shadow is no longer redrawn on every frame.

## 12.6.0 — 2026-11-05

- Update checks no longer interrupt you with a pop-up. When a new version is available, the gear on the **Settings** button turns into a blue download icon; click it to go straight to the update.
- New **About** page in Settings with the installed version, the update status, **Update and restart**, **Release notes**, **Check for updates** and this changelog. When an update is available, its release notes appear at the top of the changelog.
- **Update and restart** saves the changes you made in Settings before it updates.
- The tray menu's **About** and **Check for updates…** open the About page, and a manual check shows its result there.
- If the last check found a newer version, the app checks again right after a restart, so the download icon comes back without waiting 6 hours.
- **Later** and **Skip this version** are gone along with the pop-up.

## 12.5.0 — 2026-11-04

- The interface is in English by default.
- **Settings** → **General** → **Language** switches between English and 简体中文 as soon as you click **Save**, with no restart.
- Language lists name each language in its own language (中文, 日本語, Français…).
- The interface language never changes the translation direction, the target language or what is sent to the model.

## 12.4.1 — 2026-11-04

- Subscripts and superscripts in formulas are larger and never smaller than 10 px, including nested ones.
- Formulas match the size of the surrounding text and sit on its baseline.
- Fractions in display formulas are no longer shrunk, and formulas wider than the window break at `\quad` and `\qquad` instead of being scaled down.
- Display formulas no longer leave large gaps above and below.

## 12.4.0 — 2026-11-04

- Optional back-translation translates the result back into the source language, below the translation, so you can check its meaning. Only the translation is sent. Off by default.
- While a translation runs, **Translate** turns into **Stop**; the text received so far is kept and marked as stopped.
- Long texts no longer slow down the window or the whole computer; rendering a very long translation is about 40 times faster.
- Settings is split into **General**, **Shortcuts**, **Translation** and **API** pages.
- Windows notifications when a translation finishes can be turned off.
- The update notification can open the release page on GitHub.
- Updates are checked every 6 hours instead of once a day.
- Clicking in the source or translation clears the locate highlight.

## 12.3.4 — 2026-11-02

- The main window keeps its size after moving between monitors with different scaling.
- A maximized window stays maximized when reopened from the tray.

## 12.3.3 — 2026-10-29

- **Locate in translation** and **Locate in source** work for History entries and manual translations, not just selection results.
- **Clear** and **Edit** remove leftover formatting from the input box.

## 12.3.2 — 2026-10-27

- Faster responses from OpenRouter when thinking is turned off.
- The connection to the provider stays ready for 15 minutes after a translation, so the next one starts sooner.
- No pause when the first formula appears.
- Results render as Markdown while they stream in, without moving the scroll position.

## 12.3.1 — 2026-10-20

- A new **Edit** button opens the selected text in manual input mode.
- The **Translate** button uses a subdued blue-gray.
- The GPTSAPI, DeepSeek and OpenRouter addresses are read-only; use the OpenAI-compatible provider for a custom address.

## 12.3.0 — 2026-10-16

- **Update and restart** downloads, verifies and installs updates inside the app, and restores the old version if something goes wrong.
- The app can start when you sign in to Windows, in the tray. Off by default.
- Press Esc while recording to remove the show-window shortcut.
- Selection capture with the translation shortcut is more reliable.

## 12.2.0 — 2026-09-23

- OpenAI-compatible providers are configured separately from GPTSAPI.
- Each provider has its own address, API key, model, OCR and thinking options, kept when you switch providers or restart.
- Fetch and search the available models, or enter a model ID by hand.
- A lighter gear icon replaces the shortcut button; hover over it to see the shortcut.

## 12.1.1 — 2026-09-21

- Fixed the app closing unexpectedly when it checked for updates.

## 12.1.0 — 2026-09-20

- New OpenRouter provider for translation, dictionary lookups, alignment and image OCR.
- The version appears in the main window, Settings, the tray's **About** item and the EXE's file properties.
- The app tells you when a new release is published on GitHub.
