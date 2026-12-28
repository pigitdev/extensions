import 'package:test/test.dart';

void main() {
  test('adds', () => expect(1, 1));
  test('totals', () => expect(1, 2));
  test('later', () {}, skip: true);
}
