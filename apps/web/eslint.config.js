import js from "@eslint/js";
import ts from "typescript-eslint";

export default ts.config(
  { ignores: ["src/api/generated/**"] },
  js.configs.recommended,
  ...ts.configs.recommended,
  { files: ["scripts/**/*.mjs"], languageOptions: { globals: { process: "readonly", console: "readonly", URL: "readonly" } } },
);
