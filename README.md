# Banjo Displaie

A real-time collectible tracker overlay for Banjo-Kazooie speedruns, romhacks, and streams.

バンジョーとカズーイの大冒険・改造バンカズ向けのリアルタイム取得状況オーバーレイ（配信向け）

**UI Languages (auto-detected from Windows, English fallback):** English, 日本語, Français, Español, Português (BR), Deutsch

---

## Quick Start (English)

### 1. Download & Launch (No Python Required)

1. Download the latest **`BanjoDisplaie_vX.Y.Z_win64.zip`** from **GitHub Releases**
2. Extract the entire ZIP into any folder
3. Double-click **`BanjoDisplaie.exe`**
   - *Windows SmartScreen note*: Because this open-source app is not code-signed, Windows may show a "Windows protected your PC" warning on first launch. Click **More info** → **Run anyway** if you trust this release (you can also verify the SHA-256 checksum or build from source).
4. Launch your game — Banjo Displaie connects automatically in real time

### Counts and colours

- Every number is the **collected count only**. There is no `collected/maximum` display
- **White** = not complete yet. **Yellow** = complete
- The same rule applies to each level and to the totals at the top (Jiggies, Notes, Honeycombs, and Mumbo Tokens when the game has them)
- When Banjo Displaie cannot tell the maximum (for example, a romhack on Banjo Recompiled), the number stays white

### 2. Add to OBS Studio

1. Click **OBS Setup** in the top bar
2. Follow the 3-step guide shown in the window:
   - Add a **Browser** source in OBS
   - Check **Local file**, then click **Copy** to paste the path to `overlay.html`
   - Enter the **Width** and **Height** shown in the guide
3. Want to position the overlay before starting the game? Toggle **Sample** in the top bar to show sample collectibles (turns off automatically once a game connects)

### 3. Icons (3 Modes — No Game Assets Bundled)

Banjo Displaie does **not** ship any copyrighted game sprites. Open **Settings → Icons** to choose your preferred icon style:

1. **Built-in original icons (default)**: Original vector icons drawn in code — crisp at any zoom level, no external files needed.
2. **Game icons (local extraction)**: Click **Import from ROM / bk.o2r…** and select your own Banjo-Kazooie (US v1.0) ROM (`.z64` / `.v64` / `.n64`) or Lighthouse `bk.o2r`. The HUD sprites (including the Mumbo Token) are extracted locally into `extracted_icons/` (your source file is never modified). If you imported icons with an earlier version, only the Mumbo Token stays built-in until you import again.
3. **Custom images**: Assign any PNG / WebP / JPG per collectible, or click **Load Folder…** to load matching filenames (`jiggy`, `note`, `honeycomb`, `token`, `jinjo_blue`, `jinjo_green`, `jinjo_orange`, `jinjo_pink`, `jinjo_yellow`). Unset slots fall back to the built-in icons.

### 4. Customize Layout & Stages

- Click **Settings** in the top bar (the right-click menu is also available):
  - **Display**: Layout mode (Wide / Tall / VTuber), zoom slider, background opacity slider, always on top, and language
  - **Icons**: Switch between built-in, locally extracted game icons, and custom images
  - **Stages**: Check/uncheck unused levels for romhacks without closing the menu (saved per romhack)
  - **Advanced & Help**: Optional Lighthouse settings and troubleshooting tips
- You can also zoom with `Ctrl+Wheel`, `Ctrl++ / Ctrl+-`, and `Ctrl+0`
- Whenever you change layout, size, or visible stages, update Width and Height in OBS using the values in **OBS Setup**

### Updating to a Newer Version

- Extract the new ZIP directly over your existing `BanjoDisplaie` folder and overwrite files. Your `settings.json`, `extracted_icons/`, and OBS `overlay.html` path are preserved.

### Supported Platforms

| Platform | Description |
|---|---|
| Lighthouse | Banjo-Kazooie PC port |
| Banjo Recompiled | N64 recompilation |
| LUNA's Project64 | N64 emulator |
| RetroArch | Mupen64Plus-Next / ParallelN64 cores — **needs a one-time setting in RetroArch (see below)** |

- **Compatible ROM**: Banjo-Kazooie (US v1.0) and romhacks based on it only
- **Unused stages in romhacks**: When playing **BK4: Quest for Kurkoins**, load the ROM, right-click Banjo Displaie, and uncheck `----------------` under **Stages shown**. For single-stage and other small romhacks, use the same menu to hide any stages the hack leaves unused. Banjo Displaie remembers the selection for each emulator and ROM name.
- **Read-only**: Never writes to the game, emulator, ROM, or save files
- **LUNA's Project64**: Romhacks that patch game code (such as The Corrupted Jiggys v2.0) are also detected. If a hack relocates game data, compare numbers with the pause screen on first use
- **Per-level maximums (LUNA's Project64 and RetroArch)**: The maximums for Notes, Jiggies and Honeycombs are read from the game's own pause screen code, and used only when the game's count matches the one Banjo Displaie counted. The maximums are used to decide the colour (see **Counts and colours**) and how many honeycomb icons to show. Hacks that add **Mumbo Tokens** to the pause screen (such as BK4) also get a skull count
- **Troubleshooting**: If it cannot connect, make sure the game/emulator is not running as Administrator

### RetroArch (extra setup required)

> **Heads-up:** RetroArch support takes more effort than the other platforms. Banjo Displaie can only talk to RetroArch through RetroArch's **Network Commands** feature, which is **off by default** and hidden behind the advanced settings. You need to turn it on once, then restart RetroArch.

Tested with RetroArch 1.22.2 (Windows), Mupen64Plus-Next and ParallelN64 cores, and the Banjo-Kazooie (USA) v1.0 ROM.

1. In RetroArch, open **Settings → User Interface** and turn on **Show Advanced Settings** (otherwise the next option is hidden)
2. Open **Settings → Network** and turn on **Network Commands**. Leave **Network Command Port** at **55355**
3. **Quit RetroArch and start it again.** The setting only takes effect after a restart. RetroArch saves it when it quits
4. Load Banjo-Kazooie. Banjo Displaie connects within a few seconds

If the status line says…

- **"No reply from RetroArch"**: Network Commands is still off, RetroArch has not been restarted since you turned it on, or the port is not 55355
- **"this game is not supported"**: the running game is not Banjo-Kazooie US v1.0 (or a hack based on it). Japanese and European ROMs are not supported

Notes:

- **Read-only**: Banjo Displaie only sends read commands (`GET_STATUS`, `READ_CORE_MEMORY`, `READ_CORE_RAM`). In RetroArch 1.22.2, reading memory does not turn off RetroAchievements hardcore mode
- **Network safety**: While Network Commands is on, RetroArch accepts commands from your local network, not only from your PC. If Windows Firewall asks about RetroArch, you can choose **not** to allow it. Banjo Displaie talks to RetroArch inside your PC, so it still works. Turn Network Commands off again when you no longer need it
- **Maximums**: Same as Project64 — per-level maximums are used only when they can be read from the game's pause screen code and the counts match. Hidden stages are saved per ROM name
- **Save states and rewind**: The numbers follow save states and rewind. One limitation: the Jinjo colors remembered for *other* stages can still show colors from before the state was loaded, until you enter that stage again
- **Parallel Launcher** runs its own copy of RetroArch (ParallelN64 core). Reading from it is confirmed. It is **not** confirmed whether Parallel Launcher keeps the Network Commands setting between launches. Open the RetroArch menu during play (F1 by default) to change it

---

## 日本語ガイド

### 1. ダウンロードと起動（Python 不要）

1. **GitHub Releases** から最新の **`BanjoDisplaie_vX.Y.Z_win64.zip`** をダウンロードします
2. ZIP を任意のフォルダに丸ごと展開します
3. フォルダ内の **`BanjoDisplaie.exe`** をダブルクリックして起動します
   - *Windows SmartScreen について*: 未署名のオープンソース実行ファイルのため、初回起動時に「Windows によって PC が保護されました」と表示されることがあります。内容をご確認のうえ「**詳細情報**」→「**実行**」で起動してください（SHA-256 の照合やソースからのビルドも可能です）。
4. 対応するゲームを起動すると、自動で接続してリアルタイムに表示されます

### 数と色の見方

- どの数字も **取った数だけ** を出します。「取得/上限」の表示はありません
- **白** = まだそろっていない、**黄色** = そろった（コンプリート）
- ステージごとの数も、上の合計（ジグソー・オンプ・ハニカム、ある場合はマンボトークン）も同じ決まりです
- 上限が分からないとき（Banjo Recompiled の改造版など）は、白のままです

### 2. OBS Studio に重ねる

1. ウィンドウ上部の **「OBS連携」** ボタンをクリックします
2. 表示されたガイドの手順どおりに OBS へ「ブラウザ」ソースを追加します
   - **ローカルファイル**にチェック → ガイド上の **「コピー」** ボタンで `overlay.html` のパスを指定
   - **幅 / 高さ** → ガイドに表示される数値をコピーして入力
3. ゲーム未起動のまま位置やサイズを合わせたいときは、上部の **「サンプル」** ボタンを押すとダミーの取得状況が表示されます（ゲームに接続すると自動で OFF に戻ります）

### 3. アイコンの切り替え（3 モード・ゲーム素材非同梱）

配布パッケージにはゲーム由来の画像データを一切含んでいません。**「設定 → アイコン」** タブから 3 種類を切り替えられます：

1. **独自アイコン（既定）**: コード描画のオリジナルベクターアイコンを使用します。画像ファイル不要で、どの拡大率でもくっきり表示されます。
2. **ゲームアイコン（ローカル抽出）**: **「ROM / bk.o2r から取り込む…」** から、手元の Banjo-Kazooie (US v1.0) ROM（`.z64` / `.v64` / `.n64`）または Lighthouse の `bk.o2r` を選ぶと、必要なアイコン（マンボトークンを含む）をアプリフォルダ内の `extracted_icons/` へローカル抽出して表示します（元ファイルは一切変更しません）。以前の版で取り込んだ場合は、もう一度取り込むまでマンボトークンだけ独自アイコンになります。
3. **カスタム画像**: アイテムごとに任意の PNG / WebP / JPG を指定できます。**「フォルダから一括読み込み…」** でファイル名（`jiggy`, `note`, `honeycomb`, `token`, `jinjo_blue/green/orange/pink/yellow`）が一致する画像をまとめて読み込むことも可能です（未設定の枠は独自アイコンで補完されます）。

### 4. 見た目やステージを変える

- ウィンドウ上部の **「設定」** ボタンから変更できます（右クリックメニューも引き続き使えます）
  - **表示・見た目**: 表示モード（横長 / 縦長 / VTuber）、拡大率スライダー、背景の濃さスライダー、いつも手前、言語（6 言語対応）
  - **アイコン**: 独自アイコン / ローカル抽出ゲームアイコン / カスタム画像の切り替えと管理
  - **表示するステージ**: 改造版で使わないステージのチェックを連続でオン/オフできます（改造版ごとに自動保存）
  - **詳細・ヘルプ**: Lighthouse 用の補助設定や、よくある質問を確認できます
- メイン画面で `Ctrl+ホイール`、`Ctrl+＋／−`、`Ctrl+0` でも大きさを変えられます
- 表示モードや大きさ、表示するステージを変えたときは、**「OBS連携」** に表示される幅と高さを OBS 側にも入れ直してください

### バージョンアップ方法

- 新しい ZIP を既存の `BanjoDisplaie` フォルダへそのまま上書き展開してください。`settings.json` や抽出済みの `extracted_icons/`、OBS に登録した `overlay.html` のパスはそのまま引き継がれます。

### 対応環境

- **Lighthouse**（バンカズ PC ポート）
- **Banjo Recompiled**（N64 リコンパイル）
- **LUNA's Project64**（N64 エミュレータ）
- **RetroArch**（Mupen64Plus-Next / ParallelN64 コア）— **RetroArch 側で一度だけ設定が必要です（下の「RetroArch で使うとき」）**

- **対応 ROM**: Banjo-Kazooie **US v1.0**、およびそれをベースとした改造版のみ
- **改造版の未使用ステージ**: **BK4: Quest for Kurkoins** を遊ぶときは、ROM を読み込んだ状態で Banjo Displaie を右クリックし、**「表示するステージ」** から `----------------` のチェックを外してください。単一ステージの改造版や小規模な改造版でも、同じメニューで使われていないステージを隠せます。設定はエミュレーターと ROM 名の組み合わせごとに保存されます。
- **読み取り専用**: ゲーム・エミュレータ・ROM・セーブデータには一切書き込みを行いません
- **LUNA's Project64**: ゲームのプログラムを書き換えたハック（The Corrupted Jiggys v2.0 で確認）にも対応。データの保存場所まで変えたハックでは数が違う可能性があるので、初回はポーズ画面と見比べてください
- **ステージ別の上限（LUNA's Project64 と RetroArch）**: オンプ・ジグソー・ハニカムの上限は、ゲームのポーズ画面の処理から読みます。ゲームが数えた取得数と Banjo Displaie の数が合うときだけ使います。上限は、色の判定（上の「数と色の見方」）とハニカムのアイコンの数に使います。ポーズ画面に **マンボトークン** がある改造版（BK4 など）では、マンボトークンの数も出ます
- **つながらないとき**: ゲームやエミュレータを「管理者として実行」している場合は外してください

### RetroArch で使うとき（追加の設定が必要）

> **ご注意:** RetroArch はほかの対応環境より手間がかかります。Banjo Displaie は RetroArch の **「ネットワークコマンド」** という機能を通してしか読めません。この機能は**最初はオフ**で、詳細設定の中に隠れています。一度オンにして、RetroArch を起動し直す必要があります。

確認した環境: RetroArch 1.22.2（Windows）、Mupen64Plus-Next コアと ParallelN64 コア、Banjo-Kazooie（北米版）v1.0 の ROM。

1. RetroArch の **「設定」→「ユーザーインターフェース」** で **「詳細設定を表示」** をオンにします（オフのままだと次の項目が出てきません）
2. **「設定」→「ネットワーク」** で **「ネットワークコマンド」** をオンにします。**「ネットワークコマンドのポート」** は **55355** のままにしてください
3. **RetroArch を一度終了して、起動し直します。** 設定は起動し直したときから効きます。設定は終了時に保存されます
4. バンカズを起動すると、数秒でつながります

下の状態の文が出たときは:

- **「RetroArch から返事がありません」**: ネットワークコマンドがオフのまま、オンにしたあと RetroArch を起動し直していない、またはポートが 55355 ではない
- **「RetroArch で動いているゲームは対象外です」**: 動いているのが Banjo-Kazooie 北米版 v1.0（またはそれをもとにした改造版）ではありません。日本版・欧州版の ROM には対応していません

補足:

- **読むだけ**: 送るのは読み出しの命令（`GET_STATUS`、`READ_CORE_MEMORY`、`READ_CORE_RAM`）だけです。RetroArch 1.22.2 では、メモリを読んでも RetroAchievements のハードコアモードは解除されません
- **ネットワークの安全**: ネットワークコマンドがオンの間、RetroArch はこの PC だけでなく、同じネットワークのほかの機器からの命令も受け付けます。Windows ファイアウォールが RetroArch について聞いてきたら、**許可しなくて大丈夫です**（Banjo Displaie は PC の中だけで話すので、そのまま使えます）。使わないときは、ネットワークコマンドをオフに戻してください
- **上限**: Project64 と同じく、ゲームのポーズ画面の処理から読めて、数が合うときだけ使います。隠したステージは ROM の名前ごとに保存されます
- **ステートセーブ・巻き戻し**: 数はステートのロードや巻き戻しに合わせて変わります。ひとつだけ限界があり、今いない別のステージのジンジョーの色は、ロード前の色が残ることがあります（そのステージに入り直すと正しくなります）
- **Parallel Launcher** は中に専用の RetroArch（ParallelN64 コア）を持っています。読み取りは確認済みです。ただ、Parallel Launcher がネットワークコマンドの設定を次の起動まで保つかは**未確認**です。設定は遊んでいる最中に RetroArch のメニュー（既定は F1）から変えられます

---

## For Developers (Running / Building from Source)

- **Requirements**: Windows 10/11, Python 3.11+
- **Run from source**: Double-click `Jiggy_display.bat` (auto-creates `.venv` and installs PySide6). Uses the exact same icon modes, settings, and `extracted_icons/` folder as the standalone release.
- **Build standalone EXE & ZIP**: Install `requirements-dev.txt` (`pip install -r requirements-dev.txt`) and run `build.bat` (outputs `dist/BanjoDisplaie/` and `dist/BanjoDisplaie_v<VERSION>_win64.zip` + `.sha256`).

## Credits & Third-Party Licenses

See `THIRD_PARTY_LICENSES.txt`.

## License

MIT — see `LICENSE`.
