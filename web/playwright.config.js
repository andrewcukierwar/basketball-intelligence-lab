const python = process.env.BILL_PYTHON ?? ".venv/bin/python";
export default {
  use: { baseURL: "http://127.0.0.1:5899" },
  webServer: [
    {
      command: `"${python}" -m uvicorn api:app --port 8899`,
      url: "http://127.0.0.1:8899/api/edition",
      env: { BILL_LIVE: "synthetic" },
    },
    {
      command:
        "npm run build && npx vite preview --host 127.0.0.1 --port 5899 --strictPort",
      port: 5899,
      env: { BILL_API: "http://127.0.0.1:8899" },
    },
  ],
};
