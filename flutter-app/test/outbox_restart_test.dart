import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/thin_client.dart';

void main() {
  test('outbox_entry_and_key_survive_restart', () {
    const key = '123e4567-e89b-42d3-a456-426614174000';
    expect(kUuidV4Pattern.hasMatch(key), isTrue);
    final entries = [
      OutboxEntry(
        key: key,
        kind: 'task',
        payload: {'title': 'hello'},
        createdAt: DateTime.utc(2026, 12, 22, 10),
      ),
    ];
    // Simulate restart: persist to string, decode fresh.
    final restored = OutboxEntry.decodeAll(OutboxEntry.encodeAll(entries));
    expect(restored.length, 1);
    expect(restored.single.key, key);
    expect(restored.single.payload['title'], 'hello');
  });
}
