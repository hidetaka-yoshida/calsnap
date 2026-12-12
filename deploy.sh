#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# CalSnap (かるスナップ) Cloud Run デプロイスクリプト
#
# 使い方:
#   1) cp .env.gcp.example .env.gcp && vi .env.gcp
#   2) 初回またはVertex AI権限追加時: ./deploy.sh --init
#   3) 通常デプロイ（ソースビルド＆環境変数反映）: ./deploy.sh
#   4) 環境変数のみ更新（ビルドなし・高速）: ./deploy.sh --env-only
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f ".env.gcp" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env.gcp"
  set +a
fi

GCP_PROJECT_ID="${GCP_PROJECT_ID:-}"
GCP_REGION="${GCP_REGION:-asia-northeast1}"
SERVICE_NAME="${SERVICE_NAME:-calsnap}"
GCS_BUCKET="${GCS_BUCKET:-}"
GOOGLE_CLIENT_ID="${GOOGLE_CLIENT_ID:-}"
ALLOWED_EMAILS="${ALLOWED_EMAILS:-}"
APP_PASSCODE="${APP_PASSCODE:-}"
SESSION_SECRET="${SESSION_SECRET:-}"
VERTEX_AI_LOCATION="${VERTEX_AI_LOCATION:-global}"
VERTEX_AI_MODEL="${VERTEX_AI_MODEL:-gemini-3.1-flash-lite}"
VERTEX_AI_SUGGEST_MODEL="${VERTEX_AI_SUGGEST_MODEL:-}"
VERTEX_AI_SUGGEST_LOCATION="${VERTEX_AI_SUGGEST_LOCATION:-}"

if [[ -z "$GCP_PROJECT_ID" ]]; then
  echo "エラー: GCP_PROJECT_ID が設定されていません。.env.gcp または環境変数で指定してください。" >&2
  echo "ヒント: cp .env.gcp.example .env.gcp を実行して設定値を入力してください。" >&2
  exit 1
fi

if [[ -n "$GOOGLE_CLIENT_ID" || -n "$APP_PASSCODE" ]]; then
  if [[ -z "$SESSION_SECRET" || "${#SESSION_SECRET}" -lt 32 ]]; then
    echo "エラー: 認証有効時は 32文字以上の SESSION_SECRET を .env.gcp に設定してください。" >&2
    echo "生成例: openssl rand -hex 32" >&2
    exit 1
  fi
fi

if [[ -z "$GCS_BUCKET" ]]; then
  GCS_BUCKET="calsnap-images-${GCP_PROJECT_ID}"
fi

INIT_MODE=false
ENV_ONLY_MODE=false
case "${1:-}" in
  "")
    ;;
  "--init")
    INIT_MODE=true
    ;;
  "--env-only")
    ENV_ONLY_MODE=true
    ;;
  *)
    echo "エラー: 不明なオプション '${1}' です。(--init / --env-only)" >&2
    exit 1
    ;;
esac

echo "==> GCPプロジェクト: ${GCP_PROJECT_ID} (リージョン: ${GCP_REGION})"
echo "==> Cloud Run サービス: ${SERVICE_NAME}"
echo "==> GCS バケット: ${GCS_BUCKET}"
echo "==> Vertex AI モデル: ${VERTEX_AI_MODEL} (location: ${VERTEX_AI_LOCATION})"

if [[ "$INIT_MODE" == true ]]; then
  echo "==> [初期化] 必要なGCP APIを有効化しています..."
  gcloud services enable \
    run.googleapis.com \
    cloudbuild.googleapis.com \
    firestore.googleapis.com \
    storage.googleapis.com \
    aiplatform.googleapis.com \
    --project "$GCP_PROJECT_ID"

  echo "==> [初期化] Firestore (Nativeモード) を確認/作成しています..."
  if ! gcloud firestore databases describe --database="(default)" --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    gcloud firestore databases create \
      --database="(default)" \
      --location="$GCP_REGION" \
      --type=firestore-native \
      --project "$GCP_PROJECT_ID"
  else
    echo "    Firestore (default) は既に存在します。"
  fi

  echo "==> [初期化] Cloud Storage バケットを確認/作成しています..."
  if ! gcloud storage buckets describe "gs://${GCS_BUCKET}" --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    gcloud storage buckets create "gs://${GCS_BUCKET}" \
      --project "$GCP_PROJECT_ID" \
      --location="$GCP_REGION" \
      --uniform-bucket-level-access
  else
    echo "    バケット gs://${GCS_BUCKET} は既に存在します。"
  fi

  echo "==> [初期化] Cloud Run 実行サービスアカウントへ Vertex AI 権限 (roles/aiplatform.user) を付与しています..."
  PROJECT_NUMBER="$(gcloud projects describe "$GCP_PROJECT_ID" --format='value(projectNumber)')"
  RUNTIME_SA="${RUNTIME_SERVICE_ACCOUNT:-${PROJECT_NUMBER}-compute@developer.gserviceaccount.com}"
  gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" \
    --member="serviceAccount:${RUNTIME_SA}" \
    --role="roles/aiplatform.user" \
    --quiet >/dev/null
  echo "    権限付与完了: ${RUNTIME_SA} -> roles/aiplatform.user"
fi

# メールアドレスの '@' やカンマ等と衝突しないよう一時YAMLファイル (--env-vars-file) を使用
ENV_FILE="$(mktemp)"
chmod 600 "$ENV_FILE"
trap 'rm -f "$ENV_FILE"' EXIT

export GCP_PROJECT_ID GCS_BUCKET VERTEX_AI_LOCATION VERTEX_AI_MODEL
export VERTEX_AI_SUGGEST_MODEL VERTEX_AI_SUGGEST_LOCATION
export SESSION_SECRET GOOGLE_CLIENT_ID ALLOWED_EMAILS APP_PASSCODE

python3 - "$ENV_FILE" <<'PYEOF'
import json
import os
import sys

out_path = sys.argv[1]
keys = [
    ("STORAGE_BACKEND", "gcp"),
    ("FIRESTORE_PROJECT", os.environ["GCP_PROJECT_ID"]),
    ("VERTEX_AI_PROJECT", os.environ["GCP_PROJECT_ID"]),
    ("VERTEX_AI_LOCATION", os.environ.get("VERTEX_AI_LOCATION", "global")),
    ("VERTEX_AI_MODEL", os.environ.get("VERTEX_AI_MODEL", "gemini-3.1-flash-lite")),
    ("GCS_BUCKET", os.environ["GCS_BUCKET"]),
]
for opt_key in (
    "VERTEX_AI_SUGGEST_MODEL",
    "VERTEX_AI_SUGGEST_LOCATION",
    "SESSION_SECRET",
    "GOOGLE_CLIENT_ID",
    "ALLOWED_EMAILS",
    "APP_PASSCODE",
):
    val = os.environ.get(opt_key, "")
    if val:
        keys.append((opt_key, val))

with open(out_path, "w", encoding="utf-8") as f:
    for k, v in keys:
        f.write(f"{k}: {json.dumps(str(v), ensure_ascii=False)}\n")
PYEOF

if [[ "$ENV_ONLY_MODE" == true ]]; then
  echo "==> 環境変数のみを更新します（ビルドなし）..."
  gcloud run services update "$SERVICE_NAME" \
    --project "$GCP_PROJECT_ID" \
    --region "$GCP_REGION" \
    --env-vars-file "$ENV_FILE"
else
  echo "==> Cloud Run へビルド＆デプロイを実行します..."
  gcloud run deploy "$SERVICE_NAME" \
    --source . \
    --project "$GCP_PROJECT_ID" \
    --region "$GCP_REGION" \
    --allow-unauthenticated \
    --min-instances 0 \
    --max-instances 2 \
    --memory 256Mi \
    --env-vars-file "$ENV_FILE"
fi

echo "==> デプロイ完了！"
gcloud run services describe "$SERVICE_NAME" \
  --project "$GCP_PROJECT_ID" \
  --region "$GCP_REGION" \
  --format="value(status.url)"
