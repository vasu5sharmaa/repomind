declare module 'prismjs/components/prism-core' {
  import type { Grammar, Token } from 'prismjs';
  const PrismCore: {
    languages: Record<string, Grammar | undefined>;
    tokenize: (text: string, grammar: Grammar) => Array<string | Token>;
  };
  export default PrismCore;
}
declare module 'prismjs/components/*';
