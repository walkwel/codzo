// Shared Monaco set-up for every code editor in the app (candidate coding round and
// the administrators' problem studio): the bundled editor, its worker, the Walkwel
// themes and the snippet suggestions. ES modules run once, so importing it from
// several places registers everything exactly once.
import { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor/esm/vs/editor/editor.api";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution";
import "monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution";
import "monaco-editor/esm/vs/basic-languages/java/java.contribution";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });
// Walkwel editor themes: royal indigo syntax on white, and a midnight variant.
const bracketColors = {
  "editorBracketHighlight.foreground1": "#4d48df",
  "editorBracketHighlight.foreground2": "#c79635",
  "editorBracketHighlight.foreground3": "#13a57a",
};
monaco.editor.defineTheme("walkwel-light", {
  base: "vs",
  inherit: true,
  rules: [
    { token: "comment", foreground: "838bad", fontStyle: "italic" },
    { token: "keyword", foreground: "3f3ad0" },
    { token: "string", foreground: "0a7d5c" },
    { token: "number", foreground: "a66a0e" },
    { token: "type", foreground: "1a5aa8" },
    { token: "delimiter", foreground: "5d668e" },
  ],
  colors: {
    "editor.background": "#ffffff",
    "editor.foreground": "#1b2348",
    "editorLineNumber.foreground": "#b1b7d0",
    "editorLineNumber.activeForeground": "#2b3990",
    "editor.lineHighlightBackground": "#f4f3ff",
    "editor.lineHighlightBorder": "#00000000",
    "editor.selectionBackground": "#c8c6fb99",
    "editor.inactiveSelectionBackground": "#e6e5fe",
    "editorCursor.foreground": "#4d48df",
    "editorIndentGuide.background1": "#edeff7",
    "editorIndentGuide.activeBackground1": "#c8c6fb",
    "editorBracketMatch.background": "#e6e5fe",
    "editorBracketMatch.border": "#9d9af6",
    ...bracketColors,
  },
});
monaco.editor.defineTheme("walkwel-dark", {
  base: "vs-dark",
  inherit: true,
  rules: [
    { token: "comment", foreground: "7a81bd", fontStyle: "italic" },
    { token: "keyword", foreground: "b9b4ff" },
    { token: "string", foreground: "7fe3c3" },
    { token: "number", foreground: "eacb86" },
    { token: "type", foreground: "8fd0ff" },
    { token: "delimiter", foreground: "a9afe0" },
  ],
  colors: {
    "editor.background": "#0b1031",
    "editor.foreground": "#e4e6ff",
    "editorLineNumber.foreground": "#4e5590",
    "editorLineNumber.activeForeground": "#eacb86",
    "editor.lineHighlightBackground": "#141d58",
    "editor.lineHighlightBorder": "#00000000",
    "editor.selectionBackground": "#3a47bd99",
    "editorCursor.foreground": "#eacb86",
    "editorIndentGuide.background1": "#1e2879",
    "editorIndentGuide.activeBackground1": "#3a47bd",
    "editorWidget.background": "#0f1645",
    ...bracketColors,
  },
});
const snippets = {
  python: [
    ["for", "for ${1:item} in ${2:items}:\n    ${3:pass}"],
    ["if", "if ${1:condition}:\n    ${2:pass}"],
    ["dict", "${1:lookup} = {}"],
  ],
  cpp: [
    ["for", "for (int ${1:i} = 0; ${1:i} < ${2:n}; ++${1:i}) {\n    ${3}\n}"],
    ["unordered_map", "unordered_map<${1:int}, ${2:int}> ${3:lookup};"],
  ],
  java: [
    ["for", "for (int ${1:i} = 0; ${1:i} < ${2:n}; ${1:i}++) {\n    ${3}\n}"],
    [
      "HashMap",
      "HashMap<${1:Integer}, ${2:Integer}> ${3:lookup} = new HashMap<>();",
    ],
  ],
  c: [
    ["for", "for (int ${1:i} = 0; ${1:i} < ${2:n}; ++${1:i}) {\n    ${3}\n}"],
  ],
};
for (const [language, items] of Object.entries(snippets))
  monaco.languages.registerCompletionItemProvider(language, {
    provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position);
      return {
        suggestions: items.map(([label, insertText]) => ({
          label,
          kind: monaco.languages.CompletionItemKind.Snippet,
          insertText,
          insertTextRules:
            monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
          range: {
            startLineNumber: position.lineNumber,
            endLineNumber: position.lineNumber,
            startColumn: word.startColumn,
            endColumn: word.endColumn,
          },
        })),
      };
    },
  });

export { monaco };
