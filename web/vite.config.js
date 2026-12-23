const api = process.env.BILL_API ?? "http://127.0.0.1:8873";
export default { server: { proxy: { "/api": api, "/llms.txt": api } } };
