const backend = process.env.RENDER_API_ORIGIN?.trim()
const production = process.env.VERCEL_ENV === 'production'

if (production && !backend) {
  throw new Error('Set RENDER_API_ORIGIN to the public HTTPS origin of the Render API.')
}
if (backend && !/^https:\/\/[a-z0-9]+(?:-[a-z0-9]+)*\.onrender\.com\/?$/.test(backend)) {
  throw new Error('RENDER_API_ORIGIN must be an HTTPS onrender.com origin without a path.')
}

export const config = {
  framework: 'vite',
  installCommand: 'npm ci',
  buildCommand: 'npm run build',
  outputDirectory: 'dist',
  rewrites: [
    ...(production && backend ? [{
      source: '/api/:path*',
      destination: `${backend.replace(/\/$/, '')}/:path*`,
    }] : []),
    // Only client-side navigation falls back to the SPA. Missing assets and
    // requests to the API on preview deployments must still return 404.
    { source: '/:path((?!api(?:/|$)|assets(?:/|$)|.*\\.[^/]+$).*)', destination: '/index.html' },
  ],
}
