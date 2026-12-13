#!/usr/bin/env bash
# PreToolUse Edit|Write sur *.py — garde la règle dure n°3 : la couche IA
# est RETIRÉE (2026-12-13, décision opérateur) ; aucun nom de modèle IA dans
# le code — récit dans INCIDENTS.md, « Couche IA ».
set -uo pipefail

input=$(cat)
file=$(echo "$input" | jq -r '.tool_input.file_path // empty')
case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
case "$file" in
  *tests/*) exit 0 ;;             # un test a le droit de nommer pour vérifier
esac

texte=$(echo "$input" | jq -r '(.tool_input.new_string // .tool_input.content) // empty')
[ -z "$texte" ] && exit 0

if echo "$texte" | grep -qiE 'llama-3|llama-4|mixtral|mistral-(small|medium|large)|gemini-|gpt-|claude-|qwen|deepseek|gemma'; then
  jq -n '{hookSpecificOutput: {hookEventName: "PreToolUse",
    permissionDecision: "deny",
    permissionDecisionReason: "Règle dure n°3 : couche IA RETIRÉE le 2026-12-13 (décision opérateur) — aucun nom de modèle IA dans le code, pas de réintroduction sans instruction opérateur (gardien tests/test_ia_retiree.py). Voir INCIDENTS.md, « Couche IA »."}}'
fi
exit 0
