import { formatCounted, formatSize } from './numbers';

describe('numbers', () => {
  it('counts with separators and the right word', () => {
    expect(formatCounted(1, 'recording')).toBe('1 recording');
    expect(formatCounted(2480, 'item')).toBe('2,480 items');
  });

  it.each([
    { bytes: 72, written: '72 B' },
    { bytes: 72_704, written: '71 KB' },
    { bytes: 2_202_010, written: '2.1 MB' },
    { bytes: 327_155_712, written: '312 MB' },
    { bytes: 4_864_000_000, written: '4.53 GB' },
    { bytes: 1_048_500, written: '1.0 MB' },
    { bytes: 1_073_741_000, written: '1.00 GB' },
  ])('writes $bytes bytes as $written', ({ bytes, written }) => {
    expect(formatSize(bytes)).toBe(written);
  });
});
