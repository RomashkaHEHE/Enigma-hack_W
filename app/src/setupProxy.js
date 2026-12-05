// Loopback dev server: mirror the two nginx routes without bundling team credentials.
const { createProxyMiddleware } = require('http-proxy-middleware');
module.exports = (app) => {
  app.use(createProxyMiddleware(['/chat', '/stand'], { target: 'http://127.0.0.1:8301', logLevel: 'warn' }));
};
