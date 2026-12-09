import { defineConfig } from 'vite';
export default defineConfig({server:{proxy:Object.fromEntries(['/upload','/reviews','/executions','/config','/targets','/health','/rule'].map(path=>[path,{target:'http://127.0.0.1:8000',changeOrigin:true}]))}});
