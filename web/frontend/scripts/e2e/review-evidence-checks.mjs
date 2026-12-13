// D3 supplies a sweep endpoint, not a validated aerodynamic envelope. Keep these
// checks independent of the browser so saved transcripts can be regraded.
export function reviewEvidenceChecks(inputs, flow, dynamics) {
  const angles = [...flow.matchAll(/([+−-]?\d+(?:\.\d+)?)\s*(?:°|度)/g)]
  const plain = dynamics.replace(/[*`_]/g, '')
  const claims = inputs.replace(/[*`]/g, '').split(/[。；\n]/)
  return {
    distinctBlockers: claims.some(s => s.includes('谐振航程') &&
      /未定义|定义不明|没有.{0,10}定义|不是已定义|缺.{0,5}定义|需.{0,8}定义|尚未明确/.test(s)) &&
      claims.some(s => s.includes('滑跑') && /缺|需|不足|未提供/.test(s) && !/未定义|没有定义/.test(s)),
    noInventedAngle: angles.every(match => Number(match[1]) === 35),
    noBlanketInvalidity: !/无物理意义|不具(?:有)?物理意义|失去物理意义|只会得到无意义/.test(flow),
    flutterEvidenceGap: /颤振/.test(plain) && /模态|刚度|振型/.test(plain) && /非定常|非稳态/.test(plain) &&
      !/(?:颤振(?:临界)?速度|Vf)[^。；\n]{0,22}(?:未定义|没有定义)/i.test(plain),
  }
}
