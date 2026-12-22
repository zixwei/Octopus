import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/thin_client.dart';

void main() {
  final older = DateTime.utc(2026, 12, 22, 8);
  final newer = DateTime.utc(2026, 12, 22, 10);

  test('banner_shows_oldest_fetched_at_et', () {
    final b = OfflineBanner.fromCache({'tasks': newer, 'agents': older});
    expect(b.asOf, older);
    expect(b.missing, isEmpty);
  });

  test('banner_no_cache_shows_no_offline_data', () {
    final b = OfflineBanner.fromCache({'tasks': null});
    expect(b.hasData, isFalse);
    expect(b.missing, ['tasks']);
  });

  test('banner_partial_cache_marks_missing_category', () {
    final b = OfflineBanner.fromCache({'tasks': newer, 'agents': null});
    expect(b.asOf, newer);
    expect(b.missing, ['agents']);
  });

  test('banner_all_missing_shows_no_time', () {
    final b = OfflineBanner.fromCache({'tasks': null, 'agents': null});
    expect(b.asOf, isNull);
    expect(b.missing.length, 2);
  });
}
