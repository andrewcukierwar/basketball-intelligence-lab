export default {
  use: { baseURL: "http://127.0.0.1:5873" },
  webServer: [
    {
      command: ".venv/bin/uvicorn api:app --port 8873",
      url: "http://127.0.0.1:8873/api/edition",
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5873 --strictPort",
      port: 5873,
    },
  ],
};
