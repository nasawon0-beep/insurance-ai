import {createHandler} from './core.mjs';
Deno.serve(createHandler({env:(key:string)=>Deno.env.get(key)}));
