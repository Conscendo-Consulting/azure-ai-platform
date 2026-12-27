using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;

// Stand-ins for the parts of the API Management context that the expressions use.
public class Body
{
    private byte[] content;

    public Body(byte[] content) { this.content = content; }

    public T As<T>(bool preserveContent = false)
    {
        if (content == null) throw new InvalidOperationException("Body already read");
        var bytes = content;
        if (!preserveContent) content = null;
        if (typeof(T) == typeof(string)) return (T)(object)Encoding.UTF8.GetString(bytes);
        if (typeof(T) == typeof(byte[])) return (T)(object)bytes;
        throw new NotSupportedException();
    }
}

public class Headers
{
    public string GetValueOrDefault(string name, string fallback) { return fallback; }
}

public class Jwt
{
    public string Subject = "synthetic-caller";
}

public class Message
{
    public int StatusCode;
    public Body Body;
    public Headers Headers = new Headers();
}

public class Context
{
    public Message Request;
    public Message Response;
    public Guid RequestId = Guid.Empty;
    public Dictionary<string, object> Variables = new Dictionary<string, object>();
}

public static class Harness
{
    public static void Main()
    {
        var cases = JArray.Parse(Console.In.ReadToEnd());
        var results = new JArray();
        foreach (var item in cases)
        {
            var body = Convert.FromBase64String((string)item["body"]);
            var message = new Message { StatusCode = (int)item["status"], Body = new Body(body) };
            var context = new Context { Request = message, Response = message };
            context.Variables["ticket"] = Encoding.UTF8.GetString(body);
            results.Add(Policy.Run((string)item["expression"], context));
        }
        Console.WriteLine(results.ToString());
    }
}
