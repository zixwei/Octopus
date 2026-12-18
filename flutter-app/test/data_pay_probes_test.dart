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


  group('wuse FAIL 回归 (B1-B4/M1/M3)', () {
    Matcher invalidFormat() => throwsA(
      isA<DataPayProbeException>().having(
        (DataPayProbeException e) => e.error,
        'error',
        DataPayProbeError.invalidFormat,
      ),
    );

    test('B1 PG 非法 UTF-8 百分号四面都报 invalidFormat 不崩', () {
      for (final String bad in <String>[
        'postgresql://u%FF:p@host/db',
        'postgresql://u:p%FF@host/db',
        'postgresql://u:p%C0%80@host/db',
        'postgresql://u:p%A@host/db',
        'postgresql://u:p@host/db%FF',
        'postgresql://u:p@host/db?sslmode=%FF',
      ]) {
        expect(() => parsePostgresConnectionString(bad), invalidFormat(),
            reason: bad);
      }
    });

    test('B2 Mongo tls 大小写不敏感, 不认识值与冲突拒绝', () {
      expect(parseMongoConnectionString('mongodb://u:p@h/db?tls=TRUE').useTls,
          isTrue);
      expect(parseMongoConnectionString('mongodb://u:p@h/db?TLS=true').useTls,
          isTrue);
      expect(parseMongoConnectionString('mongodb://u:p@h/db?Ssl=False').useTls,
          isFalse);
      expect(
          parseMongoConnectionString('mongodb://u:p@h/db?tls=true&ssl=TRUE')
              .useTls,
          isTrue);
      for (final String bad in <String>[
        'mongodb://u:p@h/db?tls=1',
        'mongodb://u:p@h/db?tls=yes',
        'mongodb://u:p@h/db?SSL=on',
        'mongodb://u:p@h/db?tls=true&ssl=false',
        'mongodb://u:p@h/db?tls=false&ssl=true',
      ]) {
        expect(() => parseMongoConnectionString(bad), invalidFormat(),
            reason: bad);
      }
    });

    test('M1 Mongo 空用户标签区分未认证', () {
      expect(parseMongoConnectionString('mongodb://127.0.0.1:27017/db').label,
          contains('unauthenticated'));
      expect(
          parseMongoConnectionString('mongodb://bob:p@127.0.0.1/db').label,
          isNot(contains('unauthenticated')));
    });

    test('M3/B3 SCRAM 迭代下限 4096 与 m= 强制扩展拒绝', () {
      final ScramSha256Exchange low =
          ScramSha256Exchange(username: 'u', clientNonce: 'abc');
      expect(() => low.clientFinal('r=abcXYZ,s=AAAA,i=4095', 'pw'),
          throwsA(isA<DataPayProbeException>()));
      final ScramSha256Exchange ext =
          ScramSha256Exchange(username: 'u', clientNonce: 'abc');
      expect(
          () => ext.clientFinal('m=ext,r=abcXYZ,s=AAAA,i=4096', 'pw'),
          throwsA(isA<DataPayProbeException>()));
    });

    Future<void> pgFake(
      Future<void> Function(Socket, _Reader) script,
      String Function(int port) url,
      Matcher matcher,
    ) async {
      final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
      unawaited(() async {
        try {
          final Socket socket = await server.first;
          await script(socket, _Reader(socket));
          await socket.close();
        } catch (_) {
          // 客户端拒绝后断开, 脚本侧读失败不算测试失败。
        }
        await server.close();
      }());
      await expectLater(probePostgres(url(server.port)), matcher);
    }

    Future<void> pgStartup(Socket socket, _Reader reader,
        {bool sslN = true}) async {
      if (sslN) {
        await reader.read(8);
        socket.add(<int>[0x4E]);
      }
      final Uint8List head = await reader.read(4);
      final int length = ByteData.sublistView(head).getInt32(0, Endian.big);
      await reader.read(length - 4);
    }

    Matcher probeError(DataPayProbeError error) => throwsA(
          isA<DataPayProbeException>().having(
            (DataPayProbeException e) => e.error,
            'error',
            error,
          ),
        );

    test('B3 PG trust 裸 AuthenticationOk 不算验证通过', () async {
      await pgFake(
        (Socket socket, _Reader reader) async {
          await pgStartup(socket, reader);
          socket.add(<int>[0x52, ..._i32be(8), ..._i32be(0)]);
          socket.add(<int>[0x5A, ..._i32be(5), 0x49]);
        },
        (int port) =>
            'postgresql://alice:s3cret@127.0.0.1:$port/db?sslmode=prefer',
        probeError(DataPayProbeError.serverError),
      );
    });

    test('B4 PG prefer 非本地 TLS 被拒不回退明文', () async {
      // localhost 是 DNS 名非回环 IP 字面 (M3), 按非本地处理。
      await pgFake(
        (Socket socket, _Reader reader) async {
          await reader.read(8);
          socket.add(<int>[0x4E]);
        },
        (int port) =>
            'postgresql://alice:s3cret@localhost:$port/db?sslmode=prefer',
        probeError(DataPayProbeError.tlsUnsupported),
      );
    });

    test('B4/M7 PG MD5 非本地拒绝应答, 错误码与明文区分', () async {
      await pgFake(
        (Socket socket, _Reader reader) async {
          await pgStartup(socket, reader, sslN: false);
          socket.add(<int>[
            0x52, ..._i32be(12), ..._i32be(5), 1, 2, 3, 4,
          ]);
        },
        (int port) =>
            'postgresql://alice:s3cret@localhost:$port/db?sslmode=disable',
        probeError(DataPayProbeError.md5Refused),
      );
    });

    test('B3/B4 PG MD5 本地应答后 Ok 通过 (合法路径)', () async {
      await pgFake(
        (Socket socket, _Reader reader) async {
          await pgStartup(socket, reader, sslN: false);
          socket.add(<int>[
            0x52, ..._i32be(12), ..._i32be(5), 1, 2, 3, 4,
          ]);
          final Uint8List head = await reader.read(5);
          final int length =
              ByteData.sublistView(head, 1, 5).getInt32(0, Endian.big);
          final Uint8List body = await reader.read(length - 4);
          expect(utf8.decode(body), startsWith('md5'));
          socket.add(<int>[0x52, ..._i32be(8), ..._i32be(0)]);
          socket.add(<int>[0x5A, ..._i32be(5), 0x49]);
        },
        (int port) =>
            'postgresql://alice:s3cret@127.0.0.1:$port/db?sslmode=disable',
        completion(contains('alice@127.0.0.1:')),
      );
    });

    Future<Map<String, Object?>> mongoRead(_Reader reader) async {
      final Uint8List header = await reader.read(16);
      final int length =
          ByteData.sublistView(header, 0, 4).getInt32(0, Endian.little);
      final Uint8List rest = await reader.read(length - 16);
      return decodeBsonDocument(Uint8List.sublistView(rest, 5));
    }

    void mongoReply(Socket socket, Map<String, Object?> doc) {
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

    Future<void> mongoFake(
      Future<void> Function(Socket, _Reader, String) script,
      Matcher matcher,
    ) async {
      final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
      unawaited(() async {
        final Socket socket = await server.first;
        final _Reader reader = _Reader(socket);
        try {
          await mongoRead(reader); // hello
          mongoReply(socket, <String, Object?>{'ok': 1});
          final Map<String, Object?> start = await mongoRead(reader);
          final String clientFirst =
              utf8.decode(start['payload']! as List<int>);
          await script(socket, reader, clientFirst);
        } catch (_) {}
        await socket.close();
        await server.close();
      }());
      await expectLater(
        probeMongo('mongodb://bob:hunter2@127.0.0.1:${server.port}/appdb'
            '?authSource=admin'),
        matcher,
      );
    }

    String mongoServerFirst(String clientFirst) {
      final String nonce = clientFirst.split('r=').last;
      final String salt = base64Encode(utf8.encode('fedcba9876543210'));
      return 'r=${nonce}SRVN,s=$salt,i=4096';
    }

    String mongoServerFinal(
        String clientFirst, String serverFirst, String clientFinal) {
      final String withoutProof =
          clientFinal.substring(0, clientFinal.indexOf(',p='));
      final String authMessage =
          '${clientFirst.substring(3)},$serverFirst,$withoutProof';
      final List<int> salted = pbkdf2HmacSha256(
        utf8.encode('hunter2'),
        utf8.encode('fedcba9876543210'),
        4096,
      );
      final List<int> serverKey =
          Hmac(sha256, salted).convert(utf8.encode('Server Key')).bytes;
      final String sig = base64Encode(
          Hmac(sha256, serverKey).convert(utf8.encode(authMessage)).bytes);
      return 'v=$sig';
    }

    test('B3 Mongo done=true 空 final payload 伪造拒绝', () async {
      await mongoFake(
        (Socket socket, _Reader reader, String clientFirst) async {
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': false,
            'payload': utf8.encode(mongoServerFirst(clientFirst)),
            'ok': 1,
          });
          await mongoRead(reader); // client-final
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': true,
            'payload': <int>[],
            'ok': 1,
          });
        },
        probeError(DataPayProbeError.serverError),
      );
    });

    test('B3 Mongo saslStart 直接 done=true 伪造拒绝', () async {
      await mongoFake(
        (Socket socket, _Reader reader, String clientFirst) async {
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': true,
            'payload': <int>[],
            'ok': 1,
          });
        },
        probeError(DataPayProbeError.serverError),
      );
    });

    test('B3 Mongo 非 skipEmptyExchange: 先验签名后空包 done 通过', () async {
      await mongoFake(
        (Socket socket, _Reader reader, String clientFirst) async {
          final String serverFirst = mongoServerFirst(clientFirst);
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': false,
            'payload': utf8.encode(serverFirst),
            'ok': 1,
          });
          final Map<String, Object?> cont = await mongoRead(reader);
          final String clientFinal =
              utf8.decode(cont['payload']! as List<int>);
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': false,
            'payload': utf8.encode(
                mongoServerFinal(clientFirst, serverFirst, clientFinal)),
            'ok': 1,
          });
          final Map<String, Object?> empty = await mongoRead(reader);
          expect((empty['payload']! as List<int>).isEmpty, isTrue);
          mongoReply(socket, <String, Object?>{
            'conversationId': 7,
            'done': true,
            'payload': <int>[],
            'ok': 1,
          });
        },
        completion(contains('bob@127.0.0.1:')),
      );
    });
    test("B1' Mongo 百分号转义非法三面统一 invalidFormat 不逃逸", () {
      for (final String bad in <String>[
        'mongodb://u:p%A@host/db',
        'mongodb://u:p%@host/db',
        'mongodb://u:p%ZZ@host/db',
        'mongodb://u%FF:p@host/db',
        'mongodb://u:p@host/db%A',
        'mongodb://u:p@host/db%',
        'mongodb://u:p@host/db%ZZ',
        'mongodb://u:p@host/db?tls=%A',
        'mongodb://u:p@host/db?tls=%ZZ',
        'mongodb://u:p@host/db?authSource=%',
      ]) {
        expect(
          () => parseMongoConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      // 合法转义不误拦。
      expect(
        parseMongoConnectionString('mongodb://u%40x:p%3Ass@h/db').user,
        'u@x',
      );
    });

    test('M5 重复键冲突拒绝, 同值重复合法 (Mongo/PG)', () {
      for (final String bad in <String>[
        'mongodb://u:p@h/db?tls=true&tls=false',
        'mongodb://u:p@h/db?TLS=true&tls=false',
        'mongodb://u:p@h/db?authSource=a&authsource=b',
      ]) {
        expect(
          () => parseMongoConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      expect(
        parseMongoConnectionString('mongodb://u:p@h/db?tls=true&TLS=TRUE')
            .useTls,
        isTrue,
      );
      for (final String bad in <String>[
        'postgresql://u:p@h/db?sslmode=require&sslmode=disable',
        'postgresql://u:p@h/db?sslmode=disable&SSLMODE=require',
      ]) {
        expect(
          () => parsePostgresConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      expect(
        parsePostgresConnectionString(
          'postgresql://u:p@h/db?sslmode=require&sslmode=REQUIRE',
        ).sslMode,
        'require',
      );
    });

    test('M6 PG ssl 与 sslmode 冲突拒绝', () {
      for (final String bad in <String>[
        'postgresql://u:p@h/db?sslmode=disable&ssl=true',
        'postgresql://u:p@h/db?sslmode=require&ssl=false',
        'postgresql://u:p@h/db?sslmode=verify-full&ssl=false',
      ]) {
        expect(
          () => parsePostgresConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      expect(
        parsePostgresConnectionString(
          'postgresql://u:p@h/db?sslmode=prefer&ssl=true',
        ).sslMode,
        'require',
      );
      expect(
        parsePostgresConnectionString(
          'postgresql://u:p@h/db?sslmode=disable&ssl=false',
        ).sslMode,
        'disable',
      );
    });

    test('M8 Mongo 空用户带密码拒绝, 空用户无密码标 unauthenticated', () {
      expect(
        () => parseMongoConnectionString('mongodb://:secret@h/db'),
        invalidFormat(),
      );
      expect(
        parseMongoConnectionString('mongodb://h/db').label,
        contains('unauthenticated'),
      );
    });

    test('M7 SCRAM 空盐/短盐拒绝', () {
      for (final String salt in <String>['', 'AAAA', 'AAAAAAAAAA==']) {
        final ScramSha256Exchange exchange = ScramSha256Exchange(
          username: 'u',
          clientNonce: 'abc',
        );
        expect(
          () => exchange.clientFinal('r=abcXYZ,s=$salt,i=4096', 'pw'),
          throwsA(isA<DataPayProbeException>()),
          reason: 'salt=$salt',
        );
      }
    });

    test('Nexus 二读: sslmode 大小写合法, allow/空值拒绝, NUL 拒绝', () {
      expect(
        parsePostgresConnectionString('postgresql://u:p@h/db?sslmode=Require')
            .sslMode,
        'require',
      );
      expect(
        parsePostgresConnectionString(
          'postgresql://u:p@h/db?sslmode=VERIFY-FULL',
        ).sslMode,
        'require',
      );
      for (final String bad in <String>[
        'postgresql://u:p@h/db?sslmode=allow',
        'postgresql://u:p@h/db?sslmode=allow&ssl=true',
        'postgresql://u:p@h/db?sslmode=',
        'postgresql://u:p%00x@h/db',
        'mongodb://u:p%00@h/db',
        'mongodb://:p%00@h/db',
      ]) {
        expect(
          () => bad.startsWith('mongodb')
              ? parseMongoConnectionString(bad)
              : parsePostgresConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      // 空 query 段不误拦。
      expect(
        parseMongoConnectionString('mongodb://u:p@h/db?&tls=true&').useTls,
        isTrue,
      );
    });

    test('B5 OP_MSG kind=1 sectionLength 非法不挂死报 serverError', () async {
      for (final int badLength in <int>[-1, 0, 1, 3, 9999]) {
        final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
        unawaited(() async {
          try {
            final Socket socket = await server.first;
            final _Reader reader = _Reader(socket);
            final Uint8List header = await reader.read(16);
            final int length = ByteData.sublistView(
              header,
              0,
              4,
            ).getInt32(0, Endian.little);
            await reader.read(length - 16);
            // 回 OP_MSG: flagBits + kind=1 + 坏 sectionLength + 填充。
            final List<int> rest = <int>[
              ..._i32le(0),
              1,
              ..._i32le(badLength),
              0,
              0,
              0,
              0,
            ];
            socket.add(<int>[
              ..._i32le(16 + rest.length),
              ..._i32le(1),
              ..._i32le(0),
              ..._i32le(2013),
              ...rest,
            ]);
            await socket.flush();
          } catch (_) {}
          await server.close();
        }());
        await expectLater(
          probeMongo('mongodb://127.0.0.1:${server.port}/db')
              .timeout(const Duration(seconds: 5)),
          probeError(DataPayProbeError.serverError),
          reason: 'sectionLength=$badLength',
        );
      }
    });
  });

  group('wuse FAIL 回归 (B7/B8/M9-M13)', () {
    Matcher invalidFormat() => throwsA(
      isA<DataPayProbeException>().having(
        (DataPayProbeException e) => e.error,
        'error',
        DataPayProbeError.invalidFormat,
      ),
    );

    test('B7 Mongo/PG IPv6 带端口合法不误拦', () {
      expect(
        parseMongoConnectionString('mongodb://u:p@[::1]:27017/db').hosts,
        <(String, int)>[('::1', 27017)],
      );
      expect(
        parseMongoConnectionString('mongodb://u:p@[2001:db8::1]:27018/db')
            .hosts,
        <(String, int)>[('2001:db8::1', 27018)],
      );
      expect(
        parseMongoConnectionString('mongodb://u:p@[::1]/db').hosts,
        <(String, int)>[('::1', 27017)],
      );
      expect(
        parseMongoConnectionString('mongodb://u:p@[::1]:27017,h2:27018/db')
            .hosts
            .length,
        2,
      );
      final PostgresConnectionTarget pg = parsePostgresConnectionString(
        'postgresql://u:p@[::1]:5433/db',
      );
      expect(pg.host, '::1');
      expect(pg.port, 5433);
      expect(
        parsePostgresConnectionString('postgresql://u:p@[::1]/db').port,
        5432,
      );
    });

    test('B7 无括号多冒号与方括号畸形拒绝', () {
      for (final String bad in <String>[
        'mongodb://u:p@::1/db',
        'mongodb://u:p@2001:db8::1/db',
        'mongodb://u:p@[::1]junk/db',
        'mongodb://u:p@[::1]:/db',
        'mongodb://u:p@[]:27017/db',
        'mongodb://u:p@[::1/db',
        'mongodb://u:p@h1,,h2/db',
        'mongodb://u:p@h1,/db',
        'mongodb://u:p@[fe80::1%25eth0]/db',
        'mongodb://u:p@[fe80::1%25eth0]:27017/db',
      ]) {
        expect(
          () => parseMongoConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      expect(
        () => parsePostgresConnectionString('postgresql://u:p@::1/db'),
        invalidFormat(),
      );
      expect(
        () => parsePostgresConnectionString(
          'postgresql://u:p@[fe80::1%25eth0]:5432/db',
        ),
        invalidFormat(),
      );
    });

    test('M9/M12 端口与 host 百分号矩阵 (双路), 前导零合法', () {
      for (final String bad in <String>[
        'mongodb://u:p@h:0/db',
        'mongodb://u:p@[::1]:0/db',
        'mongodb://u:p@h:+27017/db',
        'mongodb://u:p@h:65536/db',
        'mongodb://u:p@h:99999999999999999999/db',
        'mongodb://u:p@h:/db',
        'mongodb://u:p@h: 27017/db',
        'mongodb://u:p@h%00x/db',
        'mongodb://u:p@h%FFx/db',
        'mongodb://u:p@h%41x/db',
      ]) {
        expect(
          () => parseMongoConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      for (final String bad in <String>[
        'postgresql://u:p@h:0/db',
        'postgresql://u:p@[::1]:0/db',
        'postgresql://u:p@h:+5432/db',
        'postgresql://u:p@h:65536/db',
        'postgresql://u:p@h:99999999999999999999/db',
        'postgresql://u:p@h:/db',
        'postgresql://u:p@h%00x/db',
        'postgresql://u:p@h%FFx/db',
        'postgresql://u:p@h%41x/db',
      ]) {
        expect(
          () => parsePostgresConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      // 合法不误拦: 前导零端口按数值, 转义 userinfo 照常。
      expect(
        parseMongoConnectionString('mongodb://u:p@h:027017/db').hosts.single.$2,
        27017,
      );
      expect(
        parsePostgresConnectionString('postgresql://u:p@h:05432/db').port,
        5432,
      );
      expect(
        parsePostgresConnectionString('postgresql://u%40x:p@h/db').user,
        'u@x',
      );
    });

    test('M10 authSource/database NUL 与空 authSource 拒绝', () {
      for (final String bad in <String>[
        'mongodb://u:p@h/db?authSource=a%00b',
        'mongodb://u:p@h/db%00x',
        'mongodb://u:p@h/db?authSource=',
        'mongodb://u:p@h/db?authSource',
      ]) {
        expect(
          () => parseMongoConnectionString(bad),
          invalidFormat(),
          reason: bad,
        );
      }
      expect(
        parseMongoConnectionString('mongodb://u:p@h/db?authSource=admin')
            .authSource,
        'admin',
      );
      // M13: 未知选项忽略不误拦 (replicaSet 等合法串照常解析)。
      expect(
        parseMongoConnectionString(
          'mongodb://u:p@h/db?replicaSet=rs0&retryWrites=true&tls=true',
        ).useTls,
        isTrue,
      );
    });

    test('M11 BSON 深度上限 100 接受 101 与 20000 拒绝不崩', () {
      Uint8List nested(int wraps) {
        // 每层包一层 {'n': <inner>}, 直接填缓冲 O(n) 构造
        // (逐层拷贝 20000 层是 O(n^2), 会拖挂测试)。
        final Uint8List inner =
            encodeBsonDocument(<String, Object?>{'a': 1});
        final Uint8List doc = Uint8List(inner.length + wraps * 8);
        for (int i = 0; i < wraps; i++) {
          final int offset = i * 7;
          doc.setRange(offset, offset + 4, _i32le(doc.length - i * 8));
          doc[offset + 4] = 0x03;
          doc[offset + 5] = 0x6E; // 'n'
        }
        doc.setRange(wraps * 7, wraps * 7 + inner.length, inner);
        return doc;
      }

      // wraps+1 层文档: 100 层合法, 101 层起 serverError。
      expect(decodeBsonDocument(nested(99)), isA<Map<String, Object?>>());
      for (final int wraps in <int>[100, 20000]) {
        expect(
          () => decodeBsonDocument(nested(wraps)),
          throwsA(
            isA<DataPayProbeException>().having(
              (DataPayProbeException e) => e.error,
              'error',
              DataPayProbeError.serverError,
            ),
          ),
          reason: 'wraps=$wraps',
        );
      }
    });

    test('B8 PG ParameterStatus 洪泛限时 serverError, 上限内不误拦', () async {
      Future<void> flood(int parameterStatusCount, Matcher matcher) async {
        final ServerSocket server = await ServerSocket.bind('127.0.0.1', 0);
        unawaited(() async {
          try {
            final Socket socket = await server.first;
            final _Reader reader = _Reader(socket);
            await reader.read(8); // SSLRequest
            socket.add(<int>[0x4E]); // 'N'
            final Uint8List head = await reader.read(4);
            final int length = ByteData.sublistView(head)
                .getInt32(0, Endian.big);
            await reader.read(length - 4); // StartupMessage
            final List<int> statusBody = <int>[
              ...utf8.encode('server_version'),
              0,
              ...utf8.encode('16'),
              0,
            ];
            for (int i = 0; i < parameterStatusCount; i++) {
              socket.add(<int>[
                0x53, // 'S' ParameterStatus
                ..._i32be(statusBody.length + 4),
                ...statusBody,
              ]);
            }
            final List<int> errorBody = <int>[
              0x43, // 'C'
              ...utf8.encode('28P01'),
              0,
              0,
            ];
            socket.add(<int>[
              0x45, // 'E' ErrorResponse
              ..._i32be(errorBody.length + 4),
              ...errorBody,
            ]);
            await socket.flush();
          } catch (_) {}
          await server.close();
        }());
        await expectLater(
          probePostgres('postgresql://alice:pw@127.0.0.1:${server.port}/db')
              .timeout(const Duration(seconds: 5)),
          matcher,
          reason: 'count=$parameterStatusCount',
        );
      }

      Matcher probeError(DataPayProbeError error) => throwsA(
        isA<DataPayProbeException>().having(
          (DataPayProbeException e) => e.error,
          'error',
          error,
        ),
      );
      // 上限内 (63 条 + ErrorResponse = 第 64 条) 按认证拒绝走。
      await flood(63, probeError(DataPayProbeError.authRejected));
      // 超上限 (64 条后第 65 条) serverError, 不无限拖。
      await flood(64, probeError(DataPayProbeError.serverError));
      await flood(500, probeError(DataPayProbeError.serverError));
    });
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
