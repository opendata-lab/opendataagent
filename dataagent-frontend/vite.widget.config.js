import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig({
  plugins: [
    vue({
      customElement: /packages\/agent-conversation\/src\/.*\.vue$/,
      template: {
        compilerOptions: {
          isCustomElement: (tag) => tag.startsWith('dataagent-')
        }
      }
    })
  ],
  define: {
    'process.env.NODE_ENV': JSON.stringify('production')
  },
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
      '@opendataagent/agent-conversation': resolve(
        __dirname,
        'packages/agent-conversation/src/index.js'
      )
    }
  },
  build: {
    outDir: 'dist/widget',
    emptyOutDir: false,
    cssCodeSplit: false,
    lib: {
      entry: resolve(__dirname, 'src/widget/entry.js'),
      name: 'DataAgentWidgetBundle',
      formats: ['iife'],
      fileName: () => 'dataagent-widget.bundle.js'
    },
    rollupOptions: {
      output: {
        inlineDynamicImports: true
      }
    }
  },
  test: {
    environment: 'jsdom',
    globals: true,
    css: true
  }
})
