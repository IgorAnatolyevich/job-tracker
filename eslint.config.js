// ESLint for the dashboard's script modules (src/job_tracker/web/static/js).
// No plugins or shared configs, so CI runs it with npx and nothing to install or lock.
// The rules catch mistakes, not style.

export default [
  {
    files: ["src/job_tracker/web/static/js/**/*.js"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      // The browser globals the page uses; anything else is a typo or a new dependency.
      globals: {
        window: "readonly",
        document: "readonly",
        fetch: "readonly",
        setTimeout: "readonly",
        clearTimeout: "readonly",
        setInterval: "readonly",
        Node: "readonly",
        URL: "readonly",
      },
    },
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: {
      "no-undef": "error",
      "no-unused-vars": ["error", { args: "after-used" }],
      "no-use-before-define": ["error", { functions: false }],
      "no-redeclare": "error",
      "no-shadow": "error",
      "no-const-assign": "error",
      "no-dupe-keys": "error",
      "no-duplicate-imports": "error",
      "no-self-assign": "error",
      "no-unreachable": "error",
      "no-implicit-globals": "error",
      "no-var": "error",
      "prefer-const": "error",
      eqeqeq: "error",
      "no-console": "error",
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
    },
  },
];
