import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/data_pay_probes.dart';

List<int> _i32be(int v) =>
    (ByteData(4)..setInt32(0, v, Endian.big)).buffer.asUint8List();
List<int> _i32le(int v) =>
    (ByteData(4)..setInt32(0, v, Endian.little)).buffer.asUint8List();

class _Reader {
  _Reader(Socket socket) {
    socket.listen(
      (Uint8List data) {
        _buf.addAll(data);
        _waiter?.complete();
        _waiter = null;
      },
      onDone: () {
        _done = true;
        _waiter?.complete();
        _waiter = null;
      },
    );
  }

  final List<int> _buf = <int>[];
  Completer<void>? _waiter;
  bool _done = false;

  Future<Uint8List> read(int count) async {
    while (_buf.length < count) {
      if (_done) throw StateError('closed');
      _waiter = Completer<void>();
      await _waiter!.future;
    }
    final Uint8List out = Uint8List.fromList(_buf.sublist(0, count));
    _buf.removeRange(0, count);
    return out;
  }
}

void main() {
  group('SCRAM-SHA-256', () {
    test('RFC 7677 向量: proof 与 server-final 都对', () {
      final ScramSha256Exchange exchange = ScramSha256Exchange(
        username: 'user',
        clientNonce: 'rOprNGfwEbeRWgbNEkqO',
      );
      expect(exchange.clientFirst, 'n,,n=user,r=rOprNGfwEbeRWgbNEkqO');
      final String clientFinal = exchange.clientFinal(
        'r=rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF\$k0,'
        's=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096',
        'pencil',
      );
      expect(
        clientFinal,
        endsWith('p=dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ='),
      );
      exchange.verifyServerFinal(
        'v=6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4=',
      );
    });

    test('服务器 nonce 不以客户端 nonce 开头时拒绝', () {
      final ScramSha256Exchange exchange = ScramSha256Exchange(
        username: 'user',
        clientNonce: 'abc',
      );
      expect(
        () => exchange.clientFinal('r=xyz,s=AAAA,i=4096', 'pw'),
        throwsA(isA<DataPayProbeException>()),
      );
    });
  });

  group('连接串解析', () {
    test('PostgreSQL: 转义/端口/sslmode', () {
      final PostgresConnectionTarget target = parsePostgresConnectionString(
        'postgres://u%40x:p%3Ass@db.example.com:6543/prod?sslmode=require',
      );
      expect(target.user, 'u@x');
      expect(target.password, 'p:ss');
      expect(target.port, 6543);
      expect(target.sslMode, 'require');
      expect(target.label, 'u@x@db.example.com:6543/prod');
      expect(target.label, isNot(contains('p:ss')));
    });

    test('PostgreSQL: 格式不对如实报错', () {
      for (final String bad in <String>[
        'mysql://u:p@host/db',
        'postgresql://host/db',
        'not a string',
      ]) {
        expect(
          () => parsePostgresConnectionString(bad),
          throwsA(
            isA<DataPayProbeException>().having(
              (DataPayProbeException e) => e.error,
              'error',
              DataPayProbeError.invalidFormat,
            ),
          ),
          reason: bad,
        );
      }
    });

    test('MongoDB: 多 host / tls / authSource 默认', () {
      final MongoConnectionTarget target = parseMongoConnectionString(
        'mongodb://u:p@h1:27017,h2:27018/db?tls=true',
      );
      expect(target.hosts.length, 2);
      expect(target.useTls, isTrue);
      expect(target.authSource, 'db');
      final MongoConnectionTarget noDb = parseMongoConnectionString(
        'mongodb://u:p@host',
      );
      expect(noDb.authSource, 'admin');
      expect(noDb.hosts.single.$2, 27017);
    });

    test('MongoDB: srv 如实报不支持, 不冒充', () {
      expect(
        () => parseMongoConnectionString(
          'mongodb+srv://u:p@cluster.example.net/db',
        ),
        throwsA(
          isA<DataPayProbeException>().having(
            (DataPayProbeException e) => e.error,
            'error',
            DataPayProbeError.srvUnsupported,
          ),
        ),
      );
    });
  });

  test('PostgreSQL 探活: 假服务器走完 SCRAM 认证', () async {
    final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
    final int port = server.port;
    unawaited(() async {
      final Socket socket = await server.first;
      final _Reader reader = _Reader(socket);
      final Uint8List ssl = await reader.read(8);
      expect(
        ByteData.sublistView(ssl, 4, 8).getInt32(0, Endian.big),
        80877103,
      );
      socket.add(<int>[0x4E]); // 'N': 不支持 TLS, prefer 回退明文
      final Uint8List head = await reader.read(4);
      final int length = ByteData.sublistView(head).getInt32(0, Endian.big);
      final Uint8List body = await reader.read(length - 4);
      expect(utf8.decode(body, allowMalformed: true), contains('alice'));
      final List<int> mech = <int>[...utf8.encode('SCRAM-SHA-256'), 0, 0];
      socket.add(<int>[
        0x52,
        ..._i32be(4 + 4 + mech.length),
        ..._i32be(10),
        ...mech,
      ]);
      final Uint8List h2 = await reader.read(5);
      final int len2 = ByteData.sublistView(h2, 1, 5).getInt32(0, Endian.big);
      final Uint8List b2 = await reader.read(len2 - 4);
      final int mechEnd = b2.indexOf(0);
      expect(utf8.decode(b2.sublist(0, mechEnd)), 'SCRAM-SHA-256');
      final int firstLength = ByteData.sublistView(b2, mechEnd + 1, mechEnd + 5)
          .getInt32(0, Endian.big);
      final String clientFirst = utf8.decode(
        b2.sublist(mechEnd + 5, mechEnd + 5 + firstLength),
      );
      expect(clientFirst, startsWith('n,,n=,r='));
      final String clientNonce = clientFirst.split('r=').last;
      final String salt = base64Encode(utf8.encode('0123456789abcdef'));
      final String serverFirst = 'r=${clientNonce}SERVERNONCE,s=$salt,i=4096';
      socket.add(<int>[
        0x52,
        ..._i32be(4 + 4 + serverFirst.length),
        ..._i32be(11),
        ...utf8.encode(serverFirst),
      ]);
      final Uint8List h3 = await reader.read(5);
      final int len3 = ByteData.sublistView(h3, 1, 5).getInt32(0, Endian.big);
      final String clientFinal = utf8.decode(await reader.read(len3 - 4));
      final String withoutProof = clientFinal.substring(
        0,
        clientFinal.indexOf(',p='),
      );
      final String authMessage =
          '${clientFirst.substring(3)},$serverFirst,$withoutProof';
      final List<int> salted = pbkdf2HmacSha256(
        utf8.encode('s3cret'),
        utf8.encode('0123456789abcdef'),
        4096,
      );
      // 服务器侧独立验 proof。
      final List<int> clientKey = Hmac(sha256, salted)
          .convert(utf8.encode('Client Key'))
          .bytes;
      final List<int> storedKey = sha256.convert(clientKey).bytes;
      final List<int> signature = Hmac(sha256, storedKey)
          .convert(utf8.encode(authMessage))
          .bytes;
      final List<int> proof = base64Decode(clientFinal.split(',p=').last);
      final List<int> recovered = List<int>.generate(
        32,
        (int i) => proof[i] ^ signature[i],
      );
      expect(sha256.convert(recovered).bytes, storedKey);
      final List<int> serverKey = Hmac(sha256, salted)
          .convert(utf8.encode('Server Key'))
          .bytes;
      final String serverSignature = base64Encode(
        Hmac(sha256, serverKey).convert(utf8.encode(authMessage)).bytes,
      );
      final String finalMessage = 'v=$serverSignature';
      socket.add(<int>[
        0x52,
        ..._i32be(4 + 4 + finalMessage.length),
        ..._i32be(12),
        ...utf8.encode(finalMessage),
      ]);
      socket.add(<int>[0x52, ..._i32be(8), ..._i32be(0)]);
      socket.add(<int>[0x5A, ..._i32be(5), 0x49]);
      await socket.close();
      await server.close();
    }());
    final String label = await probePostgres(
      'postgresql://alice:s3cret@127.0.0.1:$port/mydb?sslmode=prefer',
    );
    expect(label, 'alice@127.0.0.1:$port/mydb');
  });

  test('PostgreSQL 探活: 认证被拒报 authRejected 不带密码', () async {
    final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
    final int port = server.port;
    unawaited(() async {
      final Socket socket = await server.first;
      final _Reader reader = _Reader(socket);
      await reader.read(8);
      socket.add(<int>[0x4E]);
      final Uint8List head = await reader.read(4);
      final int length = ByteData.sublistView(head).getInt32(0, Endian.big);
      await reader.read(length - 4);
      final List<int> errorBody = <int>[
        0x53, ...utf8.encode('FATAL'), 0,
        0x43, ...utf8.encode('28P01'), 0,
        0x4D, ...utf8.encode('password authentication failed'), 0,
        0,
      ];
      socket.add(<int>[0x45, ..._i32be(errorBody.length + 4), ...errorBody]);
      await socket.close();
      await server.close();
    }());
    await expectLater(
      probePostgres(
        'postgresql://alice:wrongpw@127.0.0.1:$port/mydb?sslmode=prefer',
      ),
      throwsA(
        isA<DataPayProbeException>()
            .having(
              (DataPayProbeException e) => e.error,
              'error',
              DataPayProbeError.authRejected,
            )
            .having(
              (DataPayProbeException e) => e.toString(),
              'text',
              isNot(contains('wrongpw')),
            ),
      ),
    );
  });

  test('MongoDB 探活: 假服务器走完 hello + SCRAM', () async {
    final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
    final int port = server.port;

    Future<Map<String, Object?>> readCommand(_Reader reader) async {
      final Uint8List header = await reader.read(16);
      final int length = ByteData.sublistView(header, 0, 4)
          .getInt32(0, Endian.little);
      final Uint8List rest = await reader.read(length - 16);
      return decodeBsonDocument(Uint8List.sublistView(rest, 5));
    }

    void reply(Socket socket, Map<String, Object?> doc) {
      final Uint8List body = encodeBsonDocument(doc);
      socket.add(<int>[
        ..._i32le(16 + 4 + 1 + body.length),
        ..._i32le(1),
        ..._i32le(0),
        ..._i32le(2013),
        ..._i32le(0),
        0,
        ...body,
      ]);
    }

    unawaited(() async {
      final Socket socket = await server.first;
      final _Reader reader = _Reader(socket);
      final Map<String, Object?> hello = await readCommand(reader);
      expect(hello['hello'], 1);
      reply(socket, <String, Object?>{'isWritablePrimary': true, 'ok': 1});
      final Map<String, Object?> start = await readCommand(reader);
      expect(start['mechanism'], 'SCRAM-SHA-256');
      expect(start[r'$db'], 'admin');
      final String clientFirst = utf8.decode(start['payload']! as List<int>);
      expect(clientFirst, startsWith('n,,n=bob,r='));
      final String clientNonce = clientFirst.split('r=').last;
      final String salt = base64Encode(utf8.encode('fedcba9876543210'));
      final String serverFirst = 'r=${clientNonce}SRVN,s=$salt,i=4096';
      reply(socket, <String, Object?>{
        'conversationId': 7,
        'done': false,
        'payload': utf8.encode(serverFirst),
        'ok': 1,
      });
      final Map<String, Object?> cont = await readCommand(reader);
      expect(cont['conversationId'], 7);
      final String clientFinal = utf8.decode(cont['payload']! as List<int>);
      final String withoutProof = clientFinal.substring(
        0,
        clientFinal.indexOf(',p='),
      );
      final String authMessage =
          '${clientFirst.substring(3)},$serverFirst,$withoutProof';
      final List<int> salted = pbkdf2HmacSha256(
        utf8.encode('hunter2'),
        utf8.encode('fedcba9876543210'),
        4096,
      );
      final List<int> serverKey = Hmac(sha256, salted)
          .convert(utf8.encode('Server Key'))
          .bytes;
      final String serverSignature = base64Encode(
        Hmac(sha256, serverKey).convert(utf8.encode(authMessage)).bytes,
      );
      reply(socket, <String, Object?>{
        'conversationId': 7,
        'done': true,
        'payload': utf8.encode('v=$serverSignature'),
        'ok': 1,
      });
      await socket.close();
      await server.close();
    }());
    final String label = await probeMongo(
      'mongodb://bob:hunter2@127.0.0.1:$port/appdb?authSource=admin',
    );
    expect(label, 'bob@127.0.0.1:$port/appdb');
  });

  test('BSON 编解码往返 (探活响应类型)', () {
    final Map<String, Object?> doc = <String, Object?>{
      'ok': 1,
      'done': true,
      'name': 'x',
      'payload': <int>[1, 2, 3],
      'nested': <String, Object?>{'a': 2},
    };
    final Map<String, Object?> back = decodeBsonDocument(
      encodeBsonDocument(doc),
    );
    expect(back['ok'], 1);
    expect(back['done'], isTrue);
    expect(back['name'], 'x');
    expect(back['payload'], <int>[1, 2, 3]);
    expect((back['nested']! as Map<String, Object?>)['a'], 2);
  });
}
