# かるスナップ (CalSnap)｜低コスト・スマホ対応カロリー管理アプリ

スマホからの直接カメラ撮影〜画像ロードに対応し、毎日のカロリー・栄養価（PFC）を概算・記録して基礎代謝量（BMR）から良否判定と日・週・月の可視化を行うWebアプリです。

## 特長
- **スマホ最適化＆直接カメラ撮影**: 「📷 カメラで撮影する」からOS標準カメラを直接起動し、自動で軽量リサイズ（最大512px JPEG）して概算・記録できます。
- **完全無料〜超低コスト設計（APIキー管理不要）**:
  - デフォルトは内蔵日本食辞書＋画像色味ローカル推定で **APIコスト0円**。
  - 高精度AI推定は Cloud Run のサービスアカウント権限（IAM認証）で **Vertex AI (`gemini-3.1-flash-lite` / `global`)** を呼び出すため、**APIキーの発行・保存が不要**です（「✨ AI高精度」ボタンでの単発呼び出し／常時ON切替の両対応）。
- **ローカル（SQLite）とGCP（Cloud Run + Firestore + Cloud Storage）の両対応**:
  - 開発・テスト時はローカルSQLite、本番はサーバーレスなGCP構成に切り替えられます。
- **Googleアカウント認証＆家族共有対応**: `GOOGLE_CLIENT_ID` と `ALLOWED_EMAILS`、および署名鍵 `SESSION_SECRET` を設定することで、家族それぞれが安全に自分のデータ空間を利用できます。

---

## 1. ローカルでの起動方法（SQLiteモード）

```bash
cd /Users/hidetaka_private/src/pj_calsnap
python3 server.py
```

ブラウザで `http://127.0.0.1:8080` を開きます（`APP_PASSCODE=1234 python3 server.py` で簡易パスコード保護の動作確認も可能）。

---

## 2. GCP（Cloud Run + Firestore + Cloud Storage + Vertex AI）へのデプロイ手順

Cloud SQL のような時間課金インスタンスを使わず、**Cloud Run（最小インスタンス0）＋ Firestore（Nativeモード）＋ Cloud Storage ＋ Vertex AI** を使うことで、個人・家族利用では無料枠〜月十数円規模で運用できます。

### ステップ1: 設定ファイル `.env.gcp` の作成
1. GCPコンソールの **Google Auth Platform（OAuth同意画面）→ クライアント** で「ウェブアプリケーション」の **OAuth 2.0 クライアントID** を用意し、「承認済みの JavaScript 生成元」に Cloud Run のURLを登録します。
2. テンプレートから `.env.gcp` を作成し、プロジェクトID・クライアントID・許可メールアドレス・セッション署名鍵を設定します（`.env.gcp` は Git 管理・コンテナビルド対象から自動除外されます）：

```bash
cd /Users/hidetaka_private/src/pj_calsnap
cp .env.gcp.example .env.gcp
# SESSION_SECRET 用のランダム文字列生成例:
openssl rand -hex 32
vi .env.gcp
```

### ステップ2: リソース初期化＆デプロイ
初回デプロイ時、または既存環境へ **Vertex AI API 有効化＆サービスアカウント権限（`roles/aiplatform.user`）追加** を行う際は `--init` を付けて実行します：

```bash
# 初回または Vertex AI 権限セットアップ時
./deploy.sh --init

# 2回目以降の通常デプロイ
./deploy.sh
```

> ※ Cloud Run の実行サービスアカウントには以下3つのロールが必要です：
> - `roles/datastore.user`（Firestore 読み書き）
> - `roles/storage.objectAdmin`（GCS 画像バケット読み書き）
> - `roles/aiplatform.user`（Vertex AI `gemini-3.1-flash-lite` 呼び出し：`./deploy.sh --init` で自動付与）

デプロイ後に発行される `https://calsnap-xxxx.a.run.app` をスマホの Safari / Chrome で開き、「ホーム画面に追加」すると専用アイコン付きアプリとして利用できます。

---

## テスト実行

```bash
python3 -m unittest discover -s tests -v
```
